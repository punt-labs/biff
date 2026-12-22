"""Install selected Biff plugins through their local package managers."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Self, final

from pydantic import TypeAdapter

from biff.cli.devin_install import DevinRegistration, DevinUpgrade
from biff.cli.harness_receipt import HarnessReceipt
from biff.cli.native_package import NativePackage
from biff.cli.native_upgrade import NativeUpgrade, UpgradeDecisionError
from biff.cli.pi_bundle import PiBundle, PiInstallation
from biff.wire.process_run import ProcessRun
from biff.wire.supervision.runner import Supervisor

__all__ = ["HarnessInstall"]


class _HostUnavailableError(RuntimeError):
    """The host is present but policy or login prevents an automatic install."""


_MARKET = "https://github.com/punt-labs/claude-plugins.git"
_CLAUDE = "biff@punt-labs"
_VERSION = r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?"


@dataclass(frozen=True, slots=True)
class _Package:
    """Resolve the exact release and native manager once per installation."""

    name: str
    executable: str
    target: str
    asset: NativePackage | None = None
    bundle: PiBundle | None = None

    @classmethod
    def resolve(cls, name: str, target: str, executable: str) -> Self:
        version = target.rsplit("@", 1)[-1]
        if name == "opencode" and (asset := NativePackage.release(version)):
            return cls(name, executable, asset.target, asset=asset)
        if name == "pi" and (bundle := PiBundle.release(version)):
            return cls(name, executable, bundle.target, bundle=bundle)
        return cls(name, executable, target)

    def missing(self) -> bool:
        """Pi can retain a registration for a missing package."""
        return self.name == "pi" and not PiInstallation().available(self.target)

    def check_upgrade(self, current: str) -> None:
        """Avoid replacing registrations that cannot be restored locally."""
        if self.bundle and current.startswith("npm:"):
            raise _HostUnavailableError(
                "Pi: kept npm installation; inspect pi list before switching sources"
            )
        if self.name == "claude" and current and current != self.target:
            raise _HostUnavailableError(f"Claude: kept {current} (no pinned rollback)")

    def pin(self, text: str, *, preflight: bool = False) -> str:
        """Check for manual packages before matching the manager pin."""
        package = (
            "npm:@punt-labs/biff-pi"
            if self.name == "pi"
            else "@punt-labs/biff-opencode"
        )
        for line in text.splitlines():
            source = line.strip().removesuffix(" (filtered)")
            name = NativePackage.name(source)
            if name == package.removeprefix("npm:"):
                raise _HostUnavailableError(
                    f"{self.name}: preserve user installation of local {name}"
                )
            if preflight:
                PiInstallation().check_bridge(source, name)
        return self._exact_pin(text, package)

    def _exact_pin(self, text: str, package: str) -> str:
        hits: list[str] = re.findall(
            rf"(?<![\w/]){re.escape(package)}(?![\w.-])[^\r\n]*", text
        )
        if len(hits) > 1:
            raise RuntimeError(f"{self.name}: multiple registrations for {package}")
        if not hits:
            return ""
        pin = hits[0].strip()
        if not re.fullmatch(rf"{re.escape(package)}@{_VERSION}", pin):
            raise NativePackage.UserInstallationError(
                f"{self.name}: preserve user installation of {package}"
            )
        return pin


@final
class _Native:
    """One user-scoped package, independent of the shared service."""

    __slots__ = ("_local_added", "_package", "_receipt")
    _local_added: bool
    _package: _Package
    _receipt: HarnessReceipt

    def __new__(cls, name: str, target: str, executable: str) -> Self:
        self = super().__new__(cls)
        self._package = _Package.resolve(name, target, executable)
        self._local_added = False
        self._receipt = HarnessReceipt(name)
        return self

    def run(self, *args: str) -> str:
        """Avoid inheriting the caller's project scope or interactive input."""
        self._receipt.check_scope()
        argv = (self._package.executable, *args)
        try:
            return ProcessRun(
                argv, timeout=120, cwd=Path.home(), stdin=""
            ).require_text()
        except (OSError, subprocess.SubprocessError) as exc:
            if (
                self._package.name == "devin"
                and args == ("auth", "status")
                and isinstance(exc, subprocess.CalledProcessError)
                and DevinUpgrade.signed_out(f"{exc.stdout}\n{exc.stderr}")
            ):
                return "Not logged in"
            raise RuntimeError(
                f"{self._package.name}: failed {' '.join(argv)}: {exc}"
            ) from exc

    def _list(self, *args: str) -> list[dict[str, object]]:
        try:
            return TypeAdapter(list[dict[str, object]]).validate_json(self.run(*args))
        except ValueError as exc:
            raise RuntimeError(f"Invalid {self._package.name} inventory") from exc

    def marketplace(self) -> bool:
        """Refuse to redirect a named marketplace to a different source."""
        rows = self._list("plugin", "marketplace", "list", "--json")
        matches = [row for row in rows if row.get("name") == "punt-labs"]
        if not matches:
            return False
        if len(matches) != 1 or not self._trusted_market(matches[0]):
            raise RuntimeError(
                f"{self._package.name}: Check punt-labs marketplace: expected {_MARKET}"
            )
        return True

    @staticmethod
    def _trusted_market(row: dict[str, object]) -> bool:
        if row.get("source") == "github":
            return (
                row.get("repo") == "punt-labs/claude-plugins"
                and row.get("url", _MARKET) == _MARKET
            )
        return (
            row.get("source", "git") == "git"
            and row.get("url") == _MARKET
            and "repo" not in row
        )

    def _claude(self) -> str:
        rows = self._list("plugin", "list", "--json")
        matches = [row for row in rows if str(row.get("id")).split("@")[0] == "biff"]
        if not matches:
            return ""
        if len(matches) != 1 or matches[0].get("id") != _CLAUDE:
            raise _HostUnavailableError("Claude: ambiguous or unofficial Biff source")
        row = matches[0]
        if row.get("scope") != "user" or row.get("enabled") is not True:
            raise _HostUnavailableError("Claude: disabled or managed scope")
        version = str(row.get("version"))
        if not re.fullmatch(_VERSION, version):
            raise RuntimeError(f"{self._package.name}: invalid plugin version")
        return version

    def upgrade(self, request: NativeUpgrade, release: str) -> str:
        """Refresh an official plugin before starting the rollback journal."""
        if self._package.name == "devin":
            return DevinUpgrade(self.run, self._login, request, release).apply(
                self._package.target, self._receipt.owned()
            )
        if self._package.name == "claude":
            self._upgrade_claude(request)
        return ""

    def _login(self) -> None:
        self._receipt.check_scope()
        argv = (self._package.executable, "auth", "login")
        if ProcessRun(argv, timeout=None, cwd=Path.home()).exit_status():
            raise PermissionError("Devin: auth login failed")

    def _upgrade_claude(self, request: NativeUpgrade) -> None:
        current = self._claude()
        target = self._package.target
        if not request.stale(current, target):
            return
        owned = self._receipt.owned()
        if owned and owned != current:
            raise PermissionError("Claude: plugin differs from installation receipt")
        self._require_market()
        request.authorize(
            f"refresh the punt-labs marketplace and update user {_CLAUDE} "
            f"from {current} to the latest release (expected {target})"
        )
        self._require_market()
        self.check(current)
        self.run("plugin", "marketplace", "update", "punt-labs")
        self._require_market()
        if self._claude() == current:
            self.run("plugin", "update", _CLAUDE, "--scope", "user")
            self._require_market()
        self.check(target)
        if owned:
            self._receipt.record(target)

    def _require_market(self) -> None:
        if not self.marketplace():
            raise PermissionError("Claude: missing punt-labs marketplace")

    def _devin(self, *, preflight: bool) -> str:
        try:
            return DevinRegistration(self._package.target, self._local_added).current(
                self.run, preview=preflight
            )
        except PermissionError as exc:
            raise _HostUnavailableError(str(exc)) from exc

    def current(self, *, preflight: bool = False, rollback: bool = False) -> str:
        """Read the host inventory; match whole package names and exact pins."""
        if self._package.name == "claude":
            return self._claude()
        if self._package.name == "devin":
            return self._devin(preflight=preflight)
        if self._package.name == "pi":
            return self._pi(preflight=preflight)
        return self._inventory(preflight=preflight, rollback=rollback)

    def _pi(self, *, preflight: bool) -> str:
        text = self.run("list", "--no-approve").split("Project packages:")[0]
        local = self._package.bundle.registered(text) if self._package.bundle else ""
        text = PiInstallation.sources(text, local)
        return self._package.pin(text, preflight=preflight) or local

    def _inventory(self, *, preflight: bool, rollback: bool) -> str:
        raw = self.run("debug", "config", "--standalone")
        configured = self._package.pin(
            NativePackage.configured(raw, preflight=preflight)
        )
        inventory = self.run("plugin", "list", "--standalone")
        listed = self._package.pin(inventory)
        if self._package.asset:
            if configured or listed:
                raise NativePackage.UserInstallationError(
                    "OpenCode: preserve user installation of Biff"
                )
            return self._package.asset.current(inventory, rollback=rollback)
        return NativePackage.opencode_pin(
            configured, listed, self._package.target, rollback=rollback
        )

    def check(self, expected: str) -> None:
        """Require the host to confirm the requested version or absence."""
        actual = self.current()
        if actual != expected:
            raise RuntimeError(
                f"{self._package.name}: expected {expected or 'absent'}, "
                f"found {actual or 'absent'}"
            )

    def add(self, target: str) -> None:
        """Let each host edit its own settings, including comments and MCP entries."""
        if self._package.bundle and Path(target).is_absolute():
            self._package.bundle.stage(target)
        if self._package.asset:
            self._receipt.check_scope()
            self._package.asset.activate(target)
            return
        commands = {
            "claude": ("plugin", "install", _CLAUDE, "--scope", "user"),
            "devin": (
                "plugins",
                "install",
                DevinRegistration.SOURCE,
                DevinRegistration(target).flag(),
                "--yes",
            ),
            "pi": ("install", target, "--no-approve"),
            "opencode": ("plugin", "add", target),
        }
        # A native command can register the plugin and then return an error.
        # Rollback still requires the exact source and uses only --local.
        self._receipt.check_scope()
        self._local_added = (
            self._package.name == "devin" and target == DevinRegistration.SOURCE
        )
        self.run(*commands[self._package.name])

    def discard(self, target: str) -> None:
        """Unregister only Biff; retain shared resources and Claude data."""
        if self._package.asset:
            self._receipt.check_scope()
            self._package.asset.discard(target)
            return
        claude = ("plugin", "uninstall", _CLAUDE, "--scope", "user", "--keep-data")
        commands = {
            "claude": claude,
            "devin": ("plugins", "remove", "biff", DevinRegistration(target).flag()),
            "pi": ("remove", target, "--no-approve"),
            "opencode": ("plugin", "remove", target),
        }
        self.run(*commands[self._package.name])

    def _cleanup_target(self, *, rollback: bool = False) -> str:
        if self._package.name == "devin":
            registration = DevinRegistration(self._package.target, self._local_added)
            return self._package.target if registration.inventory(self.run) else ""
        return self.current(rollback=rollback)

    def restore(self, before: str, owned: str) -> None:
        """Undo a command even when it failed after changing host state."""
        now = self._cleanup_target(rollback=True)
        if now != before:
            if now and (
                now != self._package.target
                or (before and self._package.name == "claude")
            ):
                raise RuntimeError(
                    f"{self._package.name}: unexpected {now}; "
                    f"restore {before or 'absence'}"
                )
            self._restore_registration(now, before)
            self.check(before)
        self._receipt.record(owned)

    def _restore_registration(self, now: str, before: str) -> None:
        if now and (not before or self._package.bundle):
            self.discard(now)
        if before:
            self.add(before)

    def undo_market(self) -> None:
        """Undo registration only when no plugin still uses this marketplace."""
        if self._package.name != "claude":
            raise RuntimeError("Only Claude Code can remove its marketplace")
        if self.marketplace() and not any(
            str(row.get("id")).endswith("@punt-labs")
            for row in self._list("plugin", "list", "--json")
        ):
            self.run("plugin", "marketplace", "remove", "punt-labs")

    def preflight(self, *, dry_run: bool) -> None:
        """Do not adopt an installation made outside this installer."""
        if self._package.name == "claude":
            self.marketplace()
        owned = self._receipt.owned()
        current = self.current(preflight=dry_run or self._package.name != "devin")
        self._package.check_upgrade(current)
        if current and current not in (self._package.target, owned):
            raise NativePackage.UserInstallationError(
                f"{self._package.name}: preserve user installation {current}"
            )

    def verify(self, *, managed: bool = False) -> None:
        """Check the selected release and any claimed ownership."""
        if managed and self._receipt.owned() != self._package.target:
            raise RuntimeError(
                f"{self._package.name}: receipt differs from this release"
            )
        self.check(self._package.target)
        if self._package.missing():
            raise RuntimeError(f"pi: missing or stale {self._package.target}")

    def install(self, undo: list[Callable[[], None]]) -> None:
        """Register each inverse before starting a native command."""
        owned = self._receipt.owned()
        before = self.current()
        if before != self._package.target or self._package.missing():
            self._install(undo, before, owned)
        if self._package.name == "pi" and self._receipt.owned() == self._package.target:
            PiInstallation().migrate(undo, restore=False)

    def _install(self, undo: list[Callable[[], None]], before: str, owned: str) -> None:
        self._package.check_upgrade(before)
        if before and before != owned:
            raise RuntimeError(
                f"{self._package.name}: preserve user installation {before}"
            )
        if self._package.name == "claude" and not self.marketplace():
            undo.append(self.undo_market)
            self.run("plugin", "marketplace", "add", _MARKET)
        undo.append(partial(self.restore, before, owned))
        self._retire_pi(before)
        self.add(self._package.target)
        if self._package.name == "claude" and not before:
            installed = _Native(
                self._package.name, self.current(), self._package.executable
            )
            installed._receipt = self._receipt
            undo[-1] = partial(installed.restore, before, owned)
        self.verify()
        self._receipt.record(self._package.target)

    def _retire_pi(self, before: str) -> None:
        if self._package.bundle and before and before != self._package.target:
            self.discard(before)

    def removal_state(self) -> tuple[str, str]:
        """Refuse changes to a host whose package differs from the receipt."""
        owned = self._receipt.owned()
        if not owned:
            return "", ""
        # A native reinstall cannot restore an inactive Devin registration.
        before = self.current()
        if before and before != owned:
            raise RuntimeError(
                f"{self._package.name}: preserve user installation {before}"
            )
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
        if self._package.name == "pi":
            PiInstallation().migrate(undo, restore=True)
        self._receipt.record("")


@final
class HarnessInstall:
    """Apply a validated selection and retain undo actions for the caller's doctor."""

    __slots__ = ("_hosts", "_release", "_undo")

    _hosts: tuple[_Native, ...]
    _release: str
    _undo: list[Callable[[], None]]

    def __new__(
        cls,
        selected: tuple[str, ...],
        *,
        version: str,
        claude_version: str,
        executables: Mapping[str, str] | None = None,
        devin_scope: str | None = "local",
    ) -> Self:
        """Use the recorded Devin scope only for doctor and removal (None)."""
        targets = {
            "claude": claude_version,
            "devin": DevinRegistration.resolve(devin_scope, selected),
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
        self._release = version
        self._undo = []
        return self

    @staticmethod
    def remove_legacy_claude(executable: str) -> bool:
        """Return whether removal of a pre-receipt user plugin failed."""
        args = (executable, "plugin", "uninstall", _CLAUDE, "--scope", "user")
        return Supervisor.run_visible(*args) != 0

    def upgrade(self, confirm: Callable[[str], bool], *, dry_run: bool) -> str:
        """Return the skip reason, or an empty string to continue to preflight."""
        (host,) = self._hosts
        try:
            return host.upgrade(NativeUpgrade(confirm, dry_run), self._release)
        except UpgradeDecisionError as exc:
            return str(exc)
        except (OSError, RuntimeError, ValueError) as exc:
            if dry_run:
                return ""
            return str(exc) or "native upgrade failed"

    def preflight(self, *, automatic: bool = False, dry_run: bool = False) -> str:
        """Report login and policy exclusions only for automatic selection."""
        try:
            for host in self._hosts:
                host.preflight(dry_run=dry_run)
        except (_HostUnavailableError, NativePackage.UserInstallationError) as exc:
            if automatic:
                return str(exc)
            raise
        return ""

    def verify(self, *, managed: bool = False) -> None:
        """Verify all requested plugins, regardless of receipt ownership."""
        for host in self._hosts:
            host.verify(managed=managed)

    def install(self) -> None:
        """Install or repair selected plugins and roll back on failure."""
        self._undo.clear()
        self.preflight()
        self._apply(remove=False)

    def remove(self) -> None:
        """Remove only selected installations with matching ownership records."""
        self._undo.clear()
        for host in self._hosts:
            host.removal_state()
        self._apply(remove=True)

    def _apply(self, *, remove: bool) -> None:
        try:
            for host in self._hosts:
                if remove:
                    host.remove(self._undo)
                else:
                    host.install(self._undo)
        except (RuntimeError, OSError, ValueError, KeyError, KeyboardInterrupt) as exc:
            try:
                self.rollback()
            except RuntimeError as rollback:
                raise RuntimeError(f"{exc}\n{rollback}") from exc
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
