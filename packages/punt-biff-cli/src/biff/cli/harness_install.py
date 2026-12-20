"""Install selected Biff plugins through their local package managers."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Self, final

from pydantic import TypeAdapter

from biff.wire.atomic_file import AtomicFile
from biff.wire.process_run import ProcessRun

__all__ = ["HarnessInstall"]

_MARKET = "https://github.com/punt-labs/claude-plugins.git"
_CLAUDE = "biff@punt-labs"
_DEVIN = "punt-labs/biff#devin-plugin"
_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?"


@final
class _Native:
    """One user-scoped package and its receipt, independent of the shared service."""

    __slots__ = ("_name", "_receipt", "_target")

    _name: str
    _target: str
    _receipt: Path

    def __new__(cls, name: str, target: str) -> Self:
        self = super().__new__(cls)
        self._name = name
        self._target = target
        self._receipt = Path.home() / ".punt-labs/biff/plugins" / f"{name}.json"
        return self

    def run(self, *args: str) -> str:
        """Avoid inheriting the caller's project scope or interactive input."""
        argv = (self._name, *args)
        try:
            return ProcessRun(
                argv, timeout=120, cwd=Path.home(), stdin=""
            ).require_text()
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"Failed: {' '.join(argv)}: {exc}") from exc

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
                    raise RuntimeError(f"Claude: disabled or {row.get('scope')} scope")
                return str(row.get("version"))
        return ""

    def _devin(self) -> str:
        status = self.run("auth", "status")
        if not re.search(r"(?im)^logged in\b", status):
            raise RuntimeError("Devin unauthenticated: run devin auth login")
        for line in self.run("plugins", "list").splitlines():
            if re.search(r"(?i)(?<![\w-])biff(?![\w-])", line):
                if re.search(
                    r"(?i)blocked|forbidden|managed|personal|cloud|org\b", line
                ):
                    raise RuntimeError("Devin: blocked or managed Biff plugin")
                return _DEVIN
        return ""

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
        if self._name == "claude":
            self.run(
                "plugin", "update" if update else "install", _CLAUDE, "--scope", "user"
            )
        elif self._name == "devin":
            self.run("plugins", "install", _DEVIN, "--local", "--yes")
        elif self._name == "pi":
            self.run("install", target, "--no-approve")
        else:
            self.run("plugin", "add", target)

    def discard(self, target: str) -> None:
        """Unregister only Biff; retain shared resources and Claude data."""
        if self._name == "claude":
            self.run("plugin", "uninstall", _CLAUDE, "--scope", "user", "--keep-data")
        elif self._name == "devin":
            self.run("plugins", "remove", "biff", "--local")
        elif self._name == "pi":
            self.run("remove", target, "--no-approve")
        else:
            self.run("plugin", "remove", target)

    def owned(self) -> str:
        """Match only receipts written for this package and user scope."""
        if not self._receipt.exists():
            return ""
        data = TypeAdapter(dict[str, str]).validate_json(self._receipt.read_bytes())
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
            if now and now != self._target and self._name != "claude":
                raise RuntimeError(f"{self._name}: unexpected {now}; restore {before}")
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
        current = self.current()
        if current and current not in (self._target, self.owned()):
            raise RuntimeError(f"{self._name}: preserve user installation {current}")

    def verify(self) -> None:
        """Check the selected release."""
        self.check(self._target)

    def install(self, undo: list[Callable[[], None]]) -> None:
        """Register each inverse before starting a native command."""
        owned = self.owned()
        before = self.current()
        if before == self._target:
            return
        if before and before != owned:
            raise RuntimeError(f"{self._name}: preserve user installation {before}")
        if self._name == "claude" and not self.marketplace():
            undo.append(self.undo_market)
            self.run("plugin", "marketplace", "add", _MARKET)
        undo.append(partial(self.restore, before, owned))
        self.record(self._target)
        self.add(self._target, update=bool(before))
        self.verify()

    def remove(self, undo: list[Callable[[], None]]) -> None:
        """Remove only the exact package recorded in this host's receipt."""
        owned = self.owned()
        if not owned:
            return
        before = self.current()
        if before and before != owned:
            raise RuntimeError(f"{self._name}: preserve user installation {before}")
        undo.append(partial(self.restore, before, owned))
        if before:
            self.discard(before)
        self.check("")
        self.record("")


@final
class HarnessInstall:
    """Apply a validated selection and retain undo actions for the caller's doctor."""

    __slots__ = ("_hosts", "_undo")

    _hosts: tuple[_Native, ...]
    _undo: list[Callable[[], None]]

    def __new__(
        cls, selected: tuple[str, ...], *, version: str, claude_version: str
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
        if not all(re.fullmatch(_VERSION, v) for v in (version, claude_version)):
            raise RuntimeError("Expected explicit Biff and Claude release versions")
        self = super().__new__(cls)
        self._hosts = tuple(_Native(n, targets[n]) for n in dict.fromkeys(selected))
        self._undo = []
        return self

    def preflight(self) -> None:
        """Check every host before changing any host."""
        for host in self._hosts:
            host.preflight()

    def verify(self) -> None:
        """Verify all requested plugins, regardless of receipt ownership."""
        for host in self._hosts:
            host.verify()

    def install(self) -> None:
        """Install or repair selected plugins and roll back on failure."""
        self._apply(remove=False)

    def remove(self) -> None:
        """Remove only selected installations with matching ownership records."""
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
