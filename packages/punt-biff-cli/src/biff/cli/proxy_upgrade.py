"""Upgrade only for an identified, safely replaceable proxy."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import final

import typer

from biff.cli.proxy_install import ProxyInstaller
from biff.wire.process_run import ProcessRun

__all__ = ["ProxyUpgrade"]


@final
@dataclass(frozen=True, slots=True)
class ProxyUpgrade:
    """Leave absent proxies to normal provisioning and foreign ones alone."""

    path: Path
    original: os.stat_result
    brew: str

    @classmethod
    def prepare(cls, *, dry_run: bool) -> str:
        """Return a bridge skip reason or preview, empty when safe to proceed."""
        selected = shutil.which("mcp-proxy")
        if not selected:
            return ""
        path = Path(selected)
        try:
            original = path.lstat()
            version = ProxyInstaller.outdated_version()
            if not version:
                return ""
            change = cls(path, original, cls._manager(path, original))
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return f"cannot upgrade mcp-proxy: {exc}"
        return change._apply(version, dry_run=dry_run)

    def _apply(self, version: str, *, dry_run: bool) -> str:
        """Fail the installation if an upgrade that started did not finish."""
        method = "brew" if self.brew else "verified download"
        action = f"upgrade {version} at {self.path} via {method}"
        if dry_run:
            return f"would {action}"
        typer.echo(f"Updating: {action}")
        try:
            self._replace_binary()
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError(f"cannot upgrade mcp-proxy: {exc}") from exc
        return ""

    def _replace_binary(self) -> None:
        self._unchanged()
        if self.brew:
            self._brew(self.brew)
        else:
            self._local()

    def _unchanged(self) -> None:
        path, original = self.path, self.original
        current = path.lstat()
        if not all(
            (
                shutil.which("mcp-proxy") == str(path),
                os.path.samestat(current, original),
                current.st_ctime_ns == original.st_ctime_ns,
                self._manager(path, current) == self.brew,
            )
        ):
            msg = f"executable changed during upgrade: {path}"
            raise ValueError(msg)

    def _local(self) -> None:
        path = self.path
        with TemporaryDirectory(dir=path.parent) as folder:
            staged = ProxyInstaller.stage_release(Path(folder))
            staged.chmod(stat.S_IMODE(self.original.st_mode) & 0o777)
            self._unchanged()
            backup = staged.with_name("original")
            os.link(path, backup, follow_symlinks=False)
            if not os.path.samestat(backup.lstat(), self.original):
                msg = f"executable changed during upgrade: {path}"
                raise ValueError(msg)
            self._replace(staged, path, backup)

    @staticmethod
    def _replace(staged: Path, path: Path, backup: Path) -> None:
        installed = staged.stat()
        staged.replace(path)
        verified = False
        try:
            ProxyInstaller.check_path(path)
            verified = True
        finally:
            if not verified and os.path.samestat(path.lstat(), installed):
                backup.replace(path)

    @classmethod
    def _manager(cls, path: Path, info: os.stat_result) -> str:
        if stat.S_ISLNK(info.st_mode):
            brew = shutil.which("brew")
            if brew and cls._from_tap(path, Path(brew)):
                return brew
        elif cls._private_file(info) and path == ProxyInstaller.download_target():
            return ""
        msg = f"unmanaged or unsafe executable at {path}"
        raise ValueError(msg)

    @staticmethod
    def _private_file(info: os.stat_result) -> bool:
        return all(
            (
                stat.S_ISREG(info.st_mode),
                info.st_uid == os.getuid(),
                info.st_nlink == 1,
                not info.st_mode & 0o6022,
            )
        )

    @staticmethod
    def _from_tap(path: Path, brew: Path) -> bool:
        """Require the active Homebrew link and a receipt for our exact tap."""
        if path.parent != brew.parent:
            return False
        binary = path.resolve(strict=True)
        keg = binary.parent.parent
        cellar = brew.parent.parent / "Cellar/mcp-proxy"
        if keg.parent != cellar.resolve() or binary != keg / "bin/mcp-proxy":
            return False
        match json.loads((keg / "INSTALL_RECEIPT.json").read_text()):
            case {"source": {"tap": "punt-labs/tap"}}:
                return True
            case _:
                return False

    @staticmethod
    def _brew(brew: str) -> None:
        command = (brew, "upgrade", "punt-labs/tap/mcp-proxy")
        if ProcessRun(command, timeout=300, stdin="").exit_status():
            msg = "brew upgrade failed"
            raise ValueError(msg)
        ProxyInstaller.require_proxy()
