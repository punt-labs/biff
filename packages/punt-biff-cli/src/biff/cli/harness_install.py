"""Install selected Biff plugins through their local package managers."""

from __future__ import annotations

import json
import os
import re
import stat
import subprocess
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Self, final

from pydantic import JsonValue, TypeAdapter

from biff.wire.atomic_file import AtomicFile
from biff.wire.process_run import ProcessRun
from biff.wire.supervision.runner import Supervisor

__all__ = ["HarnessInstall"]


class _HostUnavailableError(RuntimeError):
    """The host is present but policy or login prevents an automatic install."""


_MARKET = "https://github.com/punt-labs/claude-plugins.git"
_CLAUDE = "biff@punt-labs"
_DEVIN = "punt-labs/biff#devin-plugin"
_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?"


@final
class _Pi:
    """Inspect only the global Pi directory, never a project's extensions."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._root = Path(os.getenv("PI_CODING_AGENT_DIR", Path.home() / ".pi/agent"))
        return self

    def available(self, target: str) -> bool:
        """Pi list includes settings entries even when npm failed."""
        path = self._root / "npm/node_modules/@punt-labs/biff-pi/package.json"
        if not path.is_file():
            return False
        try:
            data = TypeAdapter(dict[str, object]).validate_json(path.read_bytes())
        except ValueError as exc:
            raise RuntimeError(f"Invalid Pi package metadata: {path}") from exc
        return data.get("version") == target.rsplit("@", 1)[1]

    def migrate(self, undo: list[Callable[[], None]], *, restore: bool) -> None:
        """Move only pi-tools Biff symlinks, keeping relative links intact."""
        for name in ("biff.ts", "biff.js", "biff"):
            active = self._root / "extensions" / name
            parked = active.with_name(f".{name}.biff-disabled")
            src, dst = (parked, active) if restore else (active, parked)
            if not src.is_symlink() or "pi-tools" not in src.resolve().parts:
                continue
            self._move(src, dst)
            undo.append(partial(self._move, dst, src))

    @staticmethod
    def _move(src: Path, dst: Path) -> None:
        if dst.exists() or dst.is_symlink() or not src.is_symlink():
            raise RuntimeError(f"pi: restore {src} to {dst} manually")
        src.rename(dst)


@final
class _Native:
    """One user-scoped package and its receipt, independent of the shared service."""

    __slots__ = ("_executable", "_name", "_receipt", "_target")

    _name: str
    _executable: str
    _target: str
    _receipt: Path

    def __new__(cls, name: str, target: str, executable: str) -> Self:
        self = super().__new__(cls)
        self._name = name
        self._executable = executable
        self._target = target
        self._receipt = Path.home() / ".punt-labs/biff/plugins" / f"{name}.json"
        return self

    def run(self, *args: str) -> str:
        """Avoid inheriting the caller's project scope or interactive input."""
        argv = (self._executable, *args)
        try:
            return ProcessRun(
                argv, timeout=120, cwd=Path.home(), stdin=""
            ).require_text()
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"{self._name}: failed {' '.join(argv)}: {exc}") from exc

    def _list(self, *args: str) -> list[dict[str, object]]:
        try:
            return TypeAdapter(list[dict[str, object]]).validate_json(self.run(*args))
        except ValueError as exc:
            raise RuntimeError(f"Invalid {self._name} inventory") from exc

    def marketplace(self) -> bool:
        """Refuse to redirect a named marketplace to a different source."""
        for row in self._list("plugin", "marketplace", "list", "--json"):
            if row.get("name") == "punt-labs":
                if row.get("url") != _MARKET:
                    raise RuntimeError(
                        f"Check punt-labs marketplace: expected {_MARKET}"
                    )
                return True
        return False

    def _claude(self) -> str:
        for row in self._list("plugin", "list", "--json"):
            if row.get("id") == _CLAUDE:
                if row.get("scope") != "user" or row.get("enabled") is not True:
                    raise _HostUnavailableError("Claude: disabled or managed scope")
                return str(row.get("version"))
        return ""

    def _devin(self) -> str:
        status = self.run("auth", "status")
        if not re.search(r"(?im)^logged in\b", status):
            raise _HostUnavailableError("Devin unauthenticated: run devin auth login")
        for line in self.run("plugins", "list").splitlines():
            if re.search(r"(?i)(?<![\w-])biff(?![\w-])", line):
                if re.search(
                    r"(?i)blocked|forbidden|managed|personal|cloud|org\b", line
                ):
                    raise _HostUnavailableError("Devin: blocked or managed Biff plugin")
                if not re.search(r"(?i)\blocal\b", line):
                    raise RuntimeError("Devin: cannot confirm local Biff scope")
                return _DEVIN
        return ""

    def _opencode(self) -> None:
        # The host normalizes both JSONC and JSON to the V2 servers table.
        raw = self.run("debug", "config", "--standalone")
        try:
            sources = TypeAdapter(list[dict[str, JsonValue]]).validate_json(raw)
        except ValueError as exc:
            # Validation errors contain excerpts of the host's private config.
            raise RuntimeError("Invalid OpenCode configuration") from exc
        for source in sources:
            info = source.get("info")
            mcp = info.get("mcp") if isinstance(info, dict) else None
            servers = mcp.get("servers", mcp) if isinstance(mcp, dict) else None
            entry = servers.get("biff") if isinstance(servers, dict) else None
            if isinstance(entry, dict) and not entry.get("disabled"):
                raise RuntimeError(
                    "OpenCode: check legacy fixed-user mcp.biff; "
                    "disable the old server before installing the plugin"
                )

    def current(self) -> str:
        """Read the host inventory; match whole package names and exact pins."""
        if self._name == "claude":
            return self._claude()
        if self._name == "devin":
            return self._devin()
        if self._name == "pi":
            text = self.run("list", "--no-approve").split("Project packages:")[0]
        else:
            text = self.run("plugin", "list", "--standalone")
        package = self._target.rsplit("@", 1)[0]
        hits = re.findall(
            rf"(?<![\w/]){re.escape(package)}(?:@{_VERSION})?(?![\w.@-])", text
        )
        if len(hits) > 1:
            raise RuntimeError(f"{self._name}: multiple registrations for {package}")
        return hits[0] if hits else ""

    def check(self, expected: str) -> None:
        """Require the host to confirm the requested version or absence."""
        actual = self.current()
        if actual != expected:
            raise RuntimeError(
                f"{self._name}: expected {expected or 'absent'}, "
                f"found {actual or 'absent'}"
            )

    def add(self, target: str, *, update: bool) -> None:
        """Let each host edit its own settings, including comments and MCP entries."""
        action = "update" if update else "install"
        commands = {
            "claude": ("plugin", action, _CLAUDE, "--scope", "user"),
            "devin": ("plugins", "install", _DEVIN, "--local", "--yes"),
            "pi": ("install", target, "--no-approve"),
            "opencode": ("plugin", "add", target),
        }
        self.run(*commands[self._name])

    def discard(self, target: str) -> None:
        """Unregister only Biff; retain shared resources and Claude data."""
        commands = {
            "claude": (
                "plugin",
                "uninstall",
                _CLAUDE,
                "--scope",
                "user",
                "--keep-data",
            ),
            "devin": ("plugins", "remove", "biff", "--local"),
            "pi": ("remove", target, "--no-approve"),
            "opencode": ("plugin", "remove", target),
        }
        self.run(*commands[self._name])

    def owned(self) -> str:
        """Match only receipts written for this package and user scope."""
        if self._receipt.parent.is_symlink():
            raise RuntimeError(f"Unsafe receipt directory: {self._receipt.parent}")
        try:
            info = self._receipt.lstat()
        except FileNotFoundError:
            return ""
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError(f"Unsafe receipt: {self._receipt}")
        try:
            data = TypeAdapter(dict[str, str]).validate_json(self._receipt.read_bytes())
        except ValueError as exc:
            raise RuntimeError(f"Invalid receipt: {self._receipt}") from exc
        target = data.get("target", "")
        if data != {"host": self._name, "target": target} or not target:
            raise RuntimeError(f"Invalid receipt: {self._receipt}")
        return target

    def record(self, target: str) -> None:
        """Persist ownership separately for each selected host."""
        if target:
            data = {"host": self._name, "target": target}
            AtomicFile(self._receipt).write_if_changed(json.dumps(data))
        else:
            self._receipt.unlink(missing_ok=True)

    def restore(self, before: str, owned: str) -> None:
        """Undo a command even when it failed after changing host state."""
        now = self.current()
        if now != before:
            if now and now != self._target:
                raise RuntimeError(
                    f"{self._name}: unexpected {now}; restore {before or 'absence'}"
                )
            if before:
                if self._name == "claude" and now:
                    raise RuntimeError(
                        f"Restore {_CLAUDE} version {before} in user scope"
                    )
                self.add(before, update=bool(now))
            else:
                self.discard(now)
            self.check(before)
        self.record(owned)

    def undo_market(self) -> None:
        """Undo registration only when no plugin still uses this marketplace."""
        if self.marketplace() and not any(
            str(row.get("id")).endswith("@punt-labs")
            for row in self._list("plugin", "list", "--json")
        ):
            self.run("plugin", "marketplace", "remove", "punt-labs")

    def preflight(self) -> None:
        """Do not adopt an installation made outside this installer."""
        if self._name == "claude":
            self.marketplace()
        if self._name == "opencode":
            self._opencode()
        owned = self.owned()
        current = self.current()
        if current and current not in (self._target, owned):
            raise RuntimeError(f"{self._name}: preserve user installation {current}")

    def verify(self) -> None:
        """Check the selected release."""
        self.check(self._target)
        if self._name == "pi" and not _Pi().available(self._target):
            raise RuntimeError(f"pi: missing or stale {self._target}")

    def install(self, undo: list[Callable[[], None]]) -> None:
        """Register each inverse before starting a native command."""
        owned = self.owned()
        before = self.current()
        missing = self._name == "pi" and not _Pi().available(self._target)
        if before != self._target or missing:
            self._install(undo, before, owned)
        if self._name == "pi" and self.owned() == self._target:
            _Pi().migrate(undo, restore=False)

    def _install(self, undo: list[Callable[[], None]], before: str, owned: str) -> None:
        if before and before != owned:
            raise RuntimeError(f"{self._name}: preserve user installation {before}")
        if self._name == "claude" and not self.marketplace():
            undo.append(self.undo_market)
            self.run("plugin", "marketplace", "add", _MARKET)
        undo.append(partial(self.restore, before, owned))
        self.add(self._target, update=bool(before))
        if self._name == "claude" and not before:
            installed = _Native(self._name, self.current(), self._executable)
            undo[-1] = partial(installed.restore, before, owned)
        self.verify()
        self.record(self._target)

    def removal_state(self) -> tuple[str, str]:
        """Refuse changes to a host whose package differs from the receipt."""
        owned = self.owned()
        if not owned:
            return "", ""
        before = self.current()
        if before and before != owned:
            raise RuntimeError(f"{self._name}: preserve user installation {before}")
        return before, owned

    def remove(self, undo: list[Callable[[], None]]) -> None:
        """Remove only the exact package recorded in this host's receipt."""
        before, owned = self.removal_state()
        if not owned:
            return
        undo.append(partial(self.restore, before, owned))
        if before:
            self.discard(before)
        self.check("")
        if self._name == "pi":
            _Pi().migrate(undo, restore=True)
        self.record("")


@final
class HarnessInstall:
    """Apply a validated selection and retain undo actions for the caller's doctor."""

    __slots__ = ("_hosts", "_undo")

    _hosts: tuple[_Native, ...]
    _undo: list[Callable[[], None]]

    def __new__(
        cls,
        selected: tuple[str, ...],
        *,
        version: str,
        claude_version: str,
        executables: Mapping[str, str] | None = None,
    ) -> Self:
        """Pin npm packages to Biff and Claude to its independent release."""
        targets = {
            "claude": claude_version,
            "devin": _DEVIN,
            "pi": f"npm:@punt-labs/biff-pi@{version}",
            "opencode": f"@punt-labs/biff-opencode@{version}",
        }
        if set(selected).difference(targets):
            raise RuntimeError(f"Unknown plugin selection: {selected}")
        if len(set(selected)) != len(selected):
            raise RuntimeError(f"Duplicate plugin selection: {selected}")
        if not all(re.fullmatch(_VERSION, v) for v in (version, claude_version)):
            raise RuntimeError("Expected explicit Biff and Claude release versions")
        self = super().__new__(cls)
        paths = {n: n for n in selected} if executables is None else executables
        self._hosts = tuple(_Native(n, targets[n], paths[n]) for n in selected)
        self._undo = []
        return self

    @staticmethod
    def remove_legacy_claude(executable: str) -> bool:
        """Return whether removal of a pre-receipt user plugin failed."""
        args = (executable, "plugin", "uninstall", _CLAUDE, "--scope", "user")
        return Supervisor.run_visible(*args) != 0

    def preflight(self, *, automatic: bool = False) -> str:
        """Report login and policy exclusions only for automatic selection."""
        try:
            for host in self._hosts:
                host.preflight()
        except _HostUnavailableError as exc:
            if automatic:
                return str(exc)
            raise
        return ""

    def verify(self) -> None:
        """Verify all requested plugins, regardless of receipt ownership."""
        for host in self._hosts:
            host.verify()

    def install(self) -> None:
        """Install or repair selected plugins and roll back on failure."""
        self._apply(remove=False)

    def remove(self) -> None:
        """Remove only selected installations with matching ownership records."""
        for host in self._hosts:
            host.removal_state()
        self._apply(remove=True)

    def _apply(self, *, remove: bool) -> None:
        self._undo.clear()
        try:
            if not remove:
                self.preflight()
            for host in self._hosts:
                if remove:
                    host.remove(self._undo)
                else:
                    host.install(self._undo)
        except (RuntimeError, OSError, ValueError, KeyError, KeyboardInterrupt) as exc:
            self.rollback()
            if isinstance(exc, KeyboardInterrupt):
                raise
            raise RuntimeError(str(exc)) from exc

    def rollback(self) -> None:
        """Reverse the last operation and identify any incomplete restores."""
        failures: list[str] = []
        while self._undo:
            undo = self._undo.pop()
            try:
                undo()
            except (RuntimeError, OSError, ValueError) as exc:
                failures.append(str(exc))
        if failures:
            raise RuntimeError("Rollback incomplete: " + "; ".join(failures))
