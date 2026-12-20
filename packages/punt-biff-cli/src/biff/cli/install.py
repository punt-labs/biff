"""The machine-scope steps of ``biff install`` and ``biff uninstall``."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import Self, final

import typer

from biff.wire import _stdlib
from biff.wire.lifecycle import BiffdService
from biff.wire.process_run import ProcessRun

__all__ = ["MachineScope"]

_HOSTS = {
    "claude": (r"(\d+\.\d+\.\d+) \(Claude Code\)", 2),
    "devin": (r"devin v?(\d+\.\d+\.\d+)(?: \([0-9a-f]+\))?", 3000),
    "pi": (r"(\d+\.\d+\.\d+)", 1),
    "opencode": (r"opencode v?(\d+\.\d+\.\d+)", 2),
}


@dataclass(frozen=True, slots=True)
class Host:
    """A resolved executable and its observed version or reason for exclusion."""

    name: str
    executable: str = ""
    version: str = ""
    reason: str = ""

    @staticmethod
    def find(name: str) -> str | None:
        """Locate only the explicitly configured binary when overridden."""
        return shutil.which(os.environ.get(f"BIFF_{name.upper()}_BIN", name))

    @classmethod
    def detect(cls, name: str) -> Self:
        """Probe only the configured executable, isolated from project and user data."""
        binary = cls.find(name)
        if not binary:
            return cls(name, reason="missing")
        try:
            return cls(name, str(Path(binary).absolute()))._identify()
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return cls(name, binary, reason="ineligible (probe failed)")

    def _probe(self, *args: str) -> str:
        with TemporaryDirectory() as home:
            env = {
                "HOME": home,
                "PATH": os.environ.get("PATH", os.defpath),
                "PI_OFFLINE": "1",
            }
            result = ProcessRun(
                (self.executable, *args), timeout=5, cwd=Path(home), stdin="", env=env
            ).capture_text()
            if result.returncode:
                raise ValueError
            return result.stdout.strip()

    def _identify(self) -> Self:
        pattern, _ = _HOSTS[self.name]
        match = re.fullmatch(pattern, self._probe("--version"))
        if not match or not self._identity_confirmed():
            return type(self)(
                self.name, self.executable, reason="ineligible (identity)"
            )
        return self._versioned(match[1])

    def _versioned(self, version: str) -> Self:
        _, minimum = _HOSTS[self.name]
        reason = "unsupported" if int(version.split(".")[0]) < minimum else ""
        return type(self)(self.name, self.executable, version, reason)

    def _identity_confirmed(self) -> bool:
        if self.name != "pi":
            return True
        help_text = self._probe("--help", "--no-extensions", "--no-approve")
        return "pi - AI coding assistant" in help_text


@dataclass(frozen=True, slots=True)
class InstallPlan:
    """Resolve the entire request before permitting any installation step."""

    hosts: tuple[Host, ...]
    explicit: bool

    @classmethod
    def select(cls, plugins: str | None, saved: Path) -> Self:
        """Select named hosts, or discover hosts outside the saved exclusions."""
        if plugins is None:
            names = _HOSTS.keys() - cls.excluded(saved)
        else:
            names = cls._parse(plugins)
            cls._check_path(saved)
        return cls(cls._discover(names), plugins is not None)

    @staticmethod
    def _discover(names: set[str]) -> tuple[Host, ...]:
        return tuple(
            Host.detect(n) if n in names else Host(n, reason="skipped") for n in _HOSTS
        )

    @staticmethod
    def _parse(value: str) -> set[str]:
        if value == "none":
            return set()
        return InstallPlan._validate(list(map(str.strip, value.split(","))))

    @staticmethod
    def _validate(items: list[str]) -> set[str]:
        names = set(items)
        if len(names) != len(items):
            msg = "Duplicate plugin in --plugins list"
            raise ValueError(msg)
        unknown = names - _HOSTS.keys()
        if unknown:
            msg = f"Unknown plugin: {sorted(unknown)!r}"
            raise ValueError(msg)
        return names

    @classmethod
    def excluded(cls, saved: Path) -> set[str]:
        """Read only durable exclusions, independent of the current shell."""
        cls._check_path(saved)
        try:
            return cls._parse(saved.read_text().strip())
        except FileNotFoundError:
            return set()

    @staticmethod
    def _check_path(saved: Path) -> None:
        if any(p.is_symlink() for p in (saved.parent.parent, saved.parent, saved)):
            msg = f"unsafe symlinked plugin preferences: {saved}"
            raise OSError(msg)
        InstallPlan._check_file(saved)

    @staticmethod
    def _check_file(saved: Path) -> None:
        try:
            info = saved.lstat()
        except FileNotFoundError:
            return
        if not all((stat.S_ISREG(info.st_mode), info.st_uid == os.getuid())):
            msg = f"unsafe plugin preferences: {saved}"
            raise OSError(msg)

    def executables(self) -> dict[str, str]:
        """Return verified host paths in stable order."""
        return {h.name: h.executable for h in self.hosts if not h.reason}

    def unavailable(self) -> bool:
        """Reject any explicit request that discovery could not satisfy."""
        return self.explicit and any(
            h.reason not in ("", "skipped") for h in self.hosts
        )

    def after_removal(self, saved: Path) -> bytes:
        """Add removed hosts to the exclusion set without dropping prior choices."""
        excluded = self.excluded(saved).union(self.executables())
        return ",".join(sorted(excluded)).encode()

    @staticmethod
    def recorded(folder: Path) -> set[str]:
        """List host names with receipts, including hosts excluded from upgrades."""
        return {name for name in _HOSTS if (folder / f"{name}.json").exists()}

    def preferences(self) -> bytes | None:
        """Encode deliberate exclusions; discovery leaves preferences alone."""
        if not self.explicit:
            return None
        return (self._exclusions() or "none").encode()

    def _exclusions(self) -> str:
        """Serialize only deliberate exclusions, never failed probes."""
        return ",".join(h.name for h in self.hosts if h.reason == "skipped")


@final
class MachineScope:
    """What install and uninstall do for the machine apart from the plugin."""

    @staticmethod
    def preferences() -> Path:
        """Locate this user's plugin exclusions."""
        return Path.home() / ".punt-labs/biff/excluded-plugins"

    @staticmethod
    def write(path: Path, content: bytes) -> None:
        """Replace a private file atomically in its provisioned directory."""
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as staged:
            staged.write(content)
            staged.close()
            Path(staged.name).replace(path)

    @staticmethod
    def proxy_check(_host: Host) -> str:
        """Report missing or incompatible proxy before provisioning the service."""
        try:
            _ProxyProfile.require_proxy()
            _ProxyProfile().snapshot()
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            return f"blocked ({exc})"
        return ""

    @staticmethod
    def install_profile() -> Callable[[], None]:
        """Install the profile and return an inverse limited to our writes."""
        profile = _ProxyProfile()
        before = profile.snapshot()
        MachineScope.profile("install")
        return partial(profile.restore, before, profile.snapshot())

    @staticmethod
    def profile(action: str, worktree: Path | None = None) -> None:
        """Manage this user's proxy configuration without enabling a checkout."""
        _ProxyProfile(worktree).apply(action)

    @staticmethod
    def provision() -> bool:
        """Create biff's home tree and install biffd's service.

        Returns whether the service install failed.  A host with no service
        manager is not a failure, though biffd is then unsupervised; a manager
        that exists and does not answer is printed to stderr with its reason, and
        also is not, because a container that ships systemctl without running
        systemd is the same case.

        Raises:
            typer.Exit: The home tree could not be created.
        """
        try:
            # parents=True on biff alone would create this with the ambient umask.
            (Path.home() / ".punt-labs").mkdir(mode=0o700, parents=True, exist_ok=True)
            _stdlib.provision_home()
        except (OSError, RuntimeError) as exc:
            typer.echo(f"Could not create biff's home directory: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        outcome = BiffdService.for_host(partial(typer.echo, err=True)).install()
        failed = outcome.status == "failed"
        typer.echo(
            outcome.message, err=failed or outcome.status in ("unreachable", "starting")
        )
        return failed

    @staticmethod
    def deprovision() -> bool:
        """Remove biffd's service; return whether that failed.

        A host with no usable service manager has nothing to remove and prints
        nothing.
        """
        outcome = BiffdService.for_host(partial(typer.echo, err=True)).uninstall()
        failed = outcome.status == "failed"
        if outcome.status == "done" or failed:
            typer.echo(outcome.message, err=failed)
        return failed


@final
class _ProxyProfile:
    """Publish a private, validated profile and retain one rollback copy."""

    __slots__ = ("_backup", "_path")

    _path: Path
    _backup: Path

    def __new__(cls, worktree: Path | None = None) -> Self:
        """Select the production profile or a checkout-specific development name."""
        self = super().__new__(cls)
        name = "biff"
        if worktree is not None:
            key = os.fsencode(worktree.resolve())
            name = f"biff-dev-{sha256(key).hexdigest()[:16]}"
        self._path = Path.home() / ".punt-labs/mcp-proxy" / f"{name}.toml"
        self._backup = self._path.with_suffix(".previous")
        return self

    def snapshot(self) -> tuple[bytes | None, bytes | None]:
        """Capture managed content only, refusing links and unowned files."""
        if self._path.parent.exists():
            self._directory("check")
        return self._owned(self._path), self._owned(self._backup)

    def restore(
        self,
        before: tuple[bytes | None, bytes | None],
        installed: tuple[bytes | None, bytes | None],
    ) -> None:
        """Restore both files without replacing changes made after installation."""
        if self.snapshot() != installed:
            msg = f"Rollback incomplete: profile changed; inspect {self._path}"
            raise RuntimeError(msg)
        self._restore(before[0])
        if before[1] is None:
            self._backup.unlink(missing_ok=True)
        else:
            MachineScope.write(self._backup, before[1])

    def apply(self, action: str) -> None:
        """Run a machine operation and report failures without exposing secrets."""
        try:
            if action not in {"install", "remove", "rollback", "check"}:
                msg = "expected install, remove, rollback or check"
                raise ValueError(msg)
            self._manage(action)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            typer.echo(f"Biff proxy profile: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        typer.echo(f"{action}: {self._path.stem}")

    def _manage(self, action: str) -> None:
        if action == "remove":
            self._remove()
            return
        self._directory(action)
        old = self._owned(self._path)
        backup = self._owned(self._backup)
        self.require_proxy()
        if action == "check":
            self._check_permissions(backup)
            self._validate()
            return
        self._repair_backup(self._backup, backup)
        self._publish(old, self._candidate(action, backup))

    @staticmethod
    def _check_mode(path: Path) -> None:
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            msg = f"expected mode 0600 on {path}; run biff proxy-profile install"
            raise ValueError(msg)

    def _check_permissions(self, backup: bytes | None) -> None:
        self._check_mode(self._path)
        if backup is not None:
            self._check_mode(self._backup)

    @staticmethod
    def _repair_backup(path: Path, backup: bytes | None) -> None:
        if backup is not None:
            path.chmod(0o600)

    def _remove(self) -> None:
        if not self._path.parent.exists():
            return
        self._directory("remove")
        self._owned(self._path)
        self._owned(self._backup)
        self._path.unlink(missing_ok=True)
        self._backup.unlink(missing_ok=True)

    def _directory(self, action: str) -> None:
        folder = self._path.parent
        for parent in (folder.parent, folder):
            if action == "install":
                parent.mkdir(mode=0o700, exist_ok=True)
            self._verify_directory(parent)

    @staticmethod
    def _verify_directory(parent: Path) -> None:
        info = parent.lstat()
        private = info.st_uid == os.getuid() and not info.st_mode & 0o022
        if not all((stat.S_ISDIR(info.st_mode), private)):
            msg = f"unsafe configuration directory: {parent}"
            raise ValueError(msg)

    def _candidate(self, action: str, backup: bytes | None) -> bytes:
        if action == "rollback":
            if backup is None:
                msg = "no previous profile"
                raise ValueError(msg)
            return backup
        template = Path(__file__).with_name("biff.toml").read_bytes()
        return template.replace(b"[biff]", f"[{self._path.stem}]".encode())

    def _publish(self, old: bytes | None, new: bytes) -> None:
        if old == new:
            self._path.chmod(0o600)
            self._validate()
            return
        self._replace(old, new)

    def _replace(self, old: bytes | None, new: bytes) -> None:
        MachineScope.write(self._path, new)
        try:
            self._validate()
            if old is not None:
                MachineScope.write(self._backup, old)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self._restore(old)
            raise

    def _restore(self, old: bytes | None) -> None:
        if old is None:
            self._path.unlink()
        else:
            MachineScope.write(self._path, old)

    @staticmethod
    def _owned(path: Path) -> bytes | None:
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not all((stat.S_ISREG(info.st_mode), info.st_uid == os.getuid())):
            msg = f"unsafe profile: {path}"
            raise ValueError(msg)
        return _ProxyProfile._managed_content(path)

    @staticmethod
    def _managed_content(path: Path) -> bytes:
        data = path.read_bytes()
        if data.startswith(b"# Managed by biff proxy-profile\n"):
            return data
        msg = f"refusing to change unmanaged file: {path}"
        raise ValueError(msg)

    @staticmethod
    def require_proxy() -> None:
        """Require a proxy supporting version one profiles."""
        result = ProcessRun(("mcp-proxy", "--version"), timeout=5).capture_text()
        if result.returncode or not _ProxyProfile._compatible(result.stdout.strip()):
            msg = "requires mcp-proxy >= 0.7.0 with profile version 1"
            raise ValueError(msg)

    @staticmethod
    def _compatible(version: str) -> bool:
        if version == "mcp-proxy dev":
            return True
        match = re.fullmatch(r"mcp-proxy v?(\d+)\.(\d+)\.(\d+)", version)
        return match is not None and tuple(map(int, match.groups())) >= (0, 7, 0)

    def _validate(self) -> None:
        argv = (
            "mcp-proxy",
            "--config",
            self._path.stem,
            "--profile-version",
            "1",
            "--check-config",
        )
        if ProcessRun(argv, timeout=5).capture_text().returncode:
            msg = "mcp-proxy rejected the profile; run biff proxy-profile install"
            raise ValueError(msg)
