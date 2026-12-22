"""Offer an upgrade only for an identified, safely replaceable proxy."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import final

from biff.cli.proxy_install import ProxyInstaller
from biff.wire.process_run import ProcessRun

__all__ = ["ProxyUpgrade"]


@final
class ProxyUpgrade:
    """Leave absent proxies to normal provisioning and foreign ones alone."""

    @classmethod
    def prepare(cls, confirm: Callable[[str], bool], *, dry_run: bool) -> str:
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
            brew = cls._manager(path, original)
            method = "brew" if brew else "verified download"
            action = f"upgrade {version} at {path} via {method}"
            if dry_run:
                return f"would {action}"
            if not confirm(f"{action}?"):
                return "mcp-proxy upgrade declined"
            cls._unchanged(path, original, brew)
            if brew:
                cls._brew(brew)
            else:
                cls._local(path, original)
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            return f"cannot upgrade mcp-proxy: {exc}"
        return ""

    @classmethod
    def _unchanged(cls, path: Path, original: os.stat_result, brew: str) -> None:
        current = path.lstat()
        if not all(
            (
                shutil.which("mcp-proxy") == str(path),
                os.path.samestat(current, original),
                current.st_ctime_ns == original.st_ctime_ns,
                cls._manager(path, current) == brew,
            )
        ):
            msg = f"executable changed during upgrade: {path}"
            raise ValueError(msg)

    @classmethod
    def _local(cls, path: Path, original: os.stat_result) -> None:
        with TemporaryDirectory(dir=path.parent) as folder:
            staged = ProxyInstaller.stage_release(Path(folder))
            cls._unchanged(path, original, "")
            backup = staged.with_name("original")
            os.link(path, backup, follow_symlinks=False)
            if not os.path.samestat(backup.lstat(), original):
                msg = f"executable changed during upgrade: {path}"
                raise ValueError(msg)
            cls._replace(staged, path, backup)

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
