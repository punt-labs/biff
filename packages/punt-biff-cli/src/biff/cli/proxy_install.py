"""Check and install the shared mcp-proxy executable and the machine files beside it."""

from __future__ import annotations

import fcntl
import os
import platform
import re
import shutil
import stat
import subprocess
from collections.abc import Generator
from contextlib import contextmanager
from hashlib import file_digest
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import final

from biff.wire import _stdlib
from biff.wire.process_run import ProcessRun

__all__ = [
    "ProxyInstaller",
    "check_devin",
    "create_devin",
    "exclusive",
    "owned_file",
    "provision_home",
]

# https://github.com/punt-labs/mcp-proxy/releases/download/v0.7.0/checksums.txt
# Pin the checksums locally so verification precedes execution.
_DARWIN_SHA256 = {
    "amd64": "97a378de08b4c1d4982359bd4f407a1deee3e0d63f40970c44e27f5a508193bf",
    "arm64": "aa0778a77c2afa5a50f9c4ed13edcd4e5b5d63f9a7e461162c319d8fc9dbae3a",
}
_LINUX_SHA256 = {
    "amd64": "f32f1fb992efab342290e9337c637a1abd5800f1633927ab567b7d6c62569971",
    "arm64": "09fc38785c1b0ae016c751e18ca0642e5530fc3203342cb56b77cff21103e43d",
}
_CHECKSUMS = {"linux": _LINUX_SHA256, "darwin": _DARWIN_SHA256}
_VERSION = re.compile(r"mcp-proxy v?(\d+)\.(\d+)\.(\d+)")


@final
class ProxyInstaller:
    """Reuse the user's command or install one without replacing a file."""

    @staticmethod
    def available() -> bool:
        """Distinguish absence from a broken or incompatible executable."""
        if shutil.which("mcp-proxy") is None:
            return False
        ProxyInstaller.require_proxy()
        return True

    @classmethod
    def preflight(cls) -> None:
        """Check availability or a safe installation destination without writing."""
        if cls.available() or shutil.which("brew"):
            return
        cls._destination(create=False)

    @classmethod
    def download_target(cls, *, create: bool = False) -> Path:
        """Check prerequisites, optionally creating the executable directory."""
        cls._asset()
        target = cls._bin_directory(create=create) / "mcp-proxy"
        if not shutil.which("curl"):
            msg = f"curl required to install {target}"
            raise ValueError(msg)
        return target

    @classmethod
    def install(cls) -> None:
        """Prefer the package manager when available."""
        if brew := shutil.which("brew"):
            cls._brew(brew)
            return
        target = cls._destination()
        with TemporaryDirectory(dir=target.parent) as folder:
            cls._publish(cls.stage_release(Path(folder)), target)

    @classmethod
    def stage_release(cls, folder: Path) -> Path:
        """Verify a release in a private temporary directory before publication."""
        asset, digest = cls._asset()
        staged = folder / "mcp-proxy"
        cls._download(staged, asset)
        cls._verify(staged, digest)
        return staged

    @staticmethod
    def _brew(brew: str) -> None:
        command = (brew, "install", "punt-labs/tap/mcp-proxy")
        env = {**os.environ, "HOMEBREW_NO_INSTALL_UPGRADE": "1"}
        if ProcessRun(command, timeout=300, env=env, stdin="").exit_status():
            msg = "brew install punt-labs/tap/mcp-proxy failed; check brew info"
            raise ValueError(msg)
        # Never uninstall a shared formula: brew may have found an existing keg.
        ProxyInstaller.require_proxy()

    @staticmethod
    def _asset() -> tuple[str, str]:
        aliases = {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64"}
        arch = aliases.get(platform.machine())
        system = platform.system().lower()
        if system not in _CHECKSUMS or arch is None:
            msg = "install mcp-proxy >= 0.7.0 manually or install Homebrew"
            raise ValueError(msg)
        return f"mcp-proxy-{system}-{arch}", _CHECKSUMS[system][arch]

    @staticmethod
    def _bin_directory(*, create: bool) -> Path:
        local = Path.home() / ".local"
        folder = local / "bin"
        if folder not in map(Path, os.get_exec_path()):
            msg = f"add {folder} to PATH before installing mcp-proxy"
            raise ValueError(msg)
        for directory in (local, folder):
            ProxyInstaller._check_directory(directory, create=create)
        return folder

    @staticmethod
    def _check_directory(directory: Path, *, create: bool) -> None:
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        if os.path.lexists(directory):
            ProxyInstaller.verify_directory(directory)

    @classmethod
    def _destination(cls, *, create: bool = True) -> Path:
        target = cls.download_target(create=create)
        if os.path.lexists(target):
            msg = f"refusing to overwrite {target}"
            raise ValueError(msg)
        return target

    @staticmethod
    def _download(staged: Path, asset: str) -> None:
        base = "https://github.com/punt-labs/mcp-proxy/releases/download/v0.7.0"
        command = (
            "curl",
            "--disable",
            "-fsSL",
            "--proto",
            "=https",
            "--max-filesize",
            "67108864",
            "--output",
            str(staged),
            f"{base}/{asset}",
        )
        if ProcessRun(command, timeout=120, stdin="").exit_status():
            msg = "download failed; check network access to GitHub and retry"
            raise ValueError(msg)

    @staticmethod
    def _verify(staged: Path, digest: str) -> None:
        with staged.open("rb") as data:
            if file_digest(data, "sha256").hexdigest() != digest:
                msg = "mcp-proxy SHA256 mismatch; discarded download"
                raise ValueError(msg)
        staged.chmod(0o755)
        ProxyInstaller._verify_version(staged)

    @staticmethod
    def _verify_version(staged: Path) -> None:
        probe = ProcessRun((str(staged), "--version"), timeout=5).capture_text()
        if probe.returncode or probe.stdout.strip() != "mcp-proxy 0.7.0":
            msg = "unexpected mcp-proxy version; discarded download"
            raise ValueError(msg)

    @classmethod
    def _publish(cls, staged: Path, target: Path) -> None:
        target.hardlink_to(staged)
        try:
            cls.check_path(target)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            if os.path.samestat(target.lstat(), staged.stat()):
                target.unlink()
            raise

    @staticmethod
    def check_path(target: Path) -> None:
        """Re-probe through PATH after publishing a local executable."""
        if shutil.which("mcp-proxy") != str(target):
            msg = f"PATH does not select {target}; rolled back installation"
            raise ValueError(msg)
        ProxyInstaller.require_proxy()

    @staticmethod
    def require_proxy() -> None:
        """Require a proxy supporting version one profiles."""
        if ProxyInstaller.outdated_version():
            msg = "requires mcp-proxy >= 0.7.0 with profile version 1"
            raise ValueError(msg)

    @staticmethod
    def outdated_version() -> str:
        """Return the identified old release, empty for usable, or reject unknowns."""
        version = ProxyInstaller._probe()
        if ProxyInstaller._compatible(version):
            return ""
        if not _VERSION.fullmatch(version):
            msg = "unrecognized mcp-proxy version"
            raise ValueError(msg)
        return version

    @staticmethod
    def _probe() -> str:
        result = ProcessRun(
            ("mcp-proxy", "--version"), timeout=5, stdin=""
        ).capture_text()
        if result.returncode:
            msg = "mcp-proxy --version failed"
            raise ValueError(msg)
        return result.stdout.strip()

    @staticmethod
    def _compatible(version: str) -> bool:
        if version == "mcp-proxy dev":
            return True
        match = _VERSION.fullmatch(version)
        return match is not None and tuple(map(int, match.groups())) >= (0, 7, 0)

    @staticmethod
    def verify_directory(parent: Path) -> None:
        """Require a user-owned directory that others cannot modify."""
        info = parent.lstat()
        private = not info.st_mode & 0o022 or ProxyInstaller._private_proxy(
            parent, info
        )
        if not all((stat.S_ISDIR(info.st_mode), info.st_uid == os.getuid(), private)):
            msg = f"unsafe configuration directory: {parent}"
            raise ValueError(msg)

    @staticmethod
    def _private_proxy(path: Path, info: os.stat_result) -> bool:
        """Allow group writes only where a private parent prevents traversal."""
        if path != Path.home() / ".punt-labs/mcp-proxy":
            return False
        root = path.parent.lstat()
        return all(
            (
                stat.S_IMODE(info.st_mode) == 0o775,
                stat.S_ISDIR(root.st_mode),
                root.st_uid == os.getuid(),
                stat.S_IMODE(root.st_mode) == 0o700,
            )
        )

    @staticmethod
    def validate(name: str) -> None:
        """Check the selected profile with the installed executable."""
        argv = (
            "mcp-proxy",
            "--config",
            name,
            "--profile-version",
            "1",
            "--check-config",
        )
        if ProcessRun(argv, timeout=5).capture_text().returncode:
            repair = (
                "install --plugins devin"
                if name == "devin"
                else "proxy-profile install"
            )
            msg = f"mcp-proxy rejected the profile; run biff {repair}"
            raise ValueError(msg)


_DEVIN = Path(".punt-labs/mcp-proxy/devin.toml")


def check_devin(*, required: bool) -> bytes:
    """Accept only the exact profile the standalone plugin will use."""
    template = _devin_template()
    path = Path.home() / _DEVIN
    current = _read_devin(path)
    if current is not None and current[0] != template:
        msg = "unexpected devin.toml; preserve it and check the Devin plugin version"
        raise ValueError(msg)
    if required and (current is None or current[1] != 0o600):
        msg = "missing or unsafe devin.toml; run biff install --plugins devin"
        raise ValueError(msg)
    return template


def create_devin() -> None:
    """Create the Devin profile unless it exists, never replacing another file.

    A missing file is linked into place from a staged copy, so a concurrent
    creator or a crash never leaves a half-written ``devin.toml``.
    """
    template = check_devin(required=False)
    path = Path.home() / _DEVIN
    if (current := _read_devin(path)) is not None:
        if current[1] != 0o600:
            path.chmod(0o600)
        return
    with NamedTemporaryFile(dir=path.parent, prefix="tmp") as staged:
        staged.write(template)
        staged.flush()
        os.fchmod(staged.fileno(), 0o600)
        os.fsync(staged.fileno())
        os.link(staged.name, path, follow_symlinks=False)


def owned_file(path: Path, kind: str) -> os.stat_result | None:
    """Accept absent paths or regular files owned solely by this user."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if not _owned(info):
        msg = f"unsafe {kind}: {path}"
        raise OSError(msg)
    return info


def provision_home() -> None:
    """Create and validate biff's home tree before service registration."""
    root = Path.home() / ".punt-labs"
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        msg = f"unsafe or symlinked installation directory: {root}"
        raise OSError(msg)
    _stdlib.provision_home()
    ProxyInstaller.verify_directory(root / "biff")


@contextmanager
def exclusive() -> Generator[None]:
    """Serialize writers without creating files before preflight."""
    Path.home().mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(Path.home(), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            msg = "Wait for another Biff installation to finish, then retry."
            raise RuntimeError(msg) from exc
        yield
    finally:
        os.close(fd)


def _devin_template() -> bytes:
    return Path(__file__).with_name("devin.toml").read_bytes()


def _owned(info: os.stat_result) -> bool:
    return all(
        (stat.S_ISREG(info.st_mode), info.st_uid == os.getuid(), info.st_nlink == 1)
    )


def _read_devin(path: Path) -> tuple[bytes, int] | None:
    """Return the content and mode of the owned profile, or None when absent."""
    try:
        ProxyInstaller.verify_directory(path.parent.parent)
        ProxyInstaller.verify_directory(path.parent)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not _owned(info):
            msg = f"unsafe install file: {path}"
            raise OSError(msg)
        return stream.read(), stat.S_IMODE(info.st_mode)
