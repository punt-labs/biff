"""The machine-scope steps of ``biff install`` and ``biff uninstall``."""

from __future__ import annotations

import os
import re
import stat
import subprocess
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Self, final

import typer

from biff.wire import _stdlib
from biff.wire.lifecycle import BiffdService
from biff.wire.process_run import ProcessRun

__all__ = ["MachineScope"]


@final
class MachineScope:
    """What install and uninstall do for the machine apart from the plugin."""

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
        self._require_proxy()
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
        self._write(self._path, new)
        try:
            self._validate()
            if old is not None:
                self._write(self._backup, old)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            self._restore(old)
            raise

    def _restore(self, old: bytes | None) -> None:
        if old is None:
            self._path.unlink()
        else:
            self._write(self._path, old)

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
    def _write(path: Path, content: bytes) -> None:
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as staged:
            staged.write(content)
            staged.close()
            Path(staged.name).replace(path)

    @staticmethod
    def _require_proxy() -> None:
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
