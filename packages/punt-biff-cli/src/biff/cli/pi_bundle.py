"""Install the wheel's Pi extension through Pi's local package manager."""

from __future__ import annotations

import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, ClassVar, Self, final
from urllib.parse import urlsplit

from biff.cli.native_package import NativePackage

if TYPE_CHECKING:
    from pydantic import JsonValue


@dataclass(frozen=True, slots=True)
class PiBundle:
    """Keep each installed version available for native rollback."""

    SOURCE: ClassVar[Path] = Path(__file__).with_name("pi")
    FILES: ClassVar[tuple[str, ...]] = ("LICENSE", "index.ts", "package.json")
    store: Path
    target: str

    @classmethod
    def release(cls, version: str) -> Self | None:
        """Release wheels carry the package. Support older npm installations too."""
        if not cls.SOURCE.exists():
            return None
        manifest = NativePackage.metadata(cls.SOURCE / "package.json")
        if (
            manifest.get("name") != "@punt-labs/biff-pi"
            or manifest.get("version") != version
        ):
            raise RuntimeError("Pi package does not match the CLI release")
        store = Path.home() / ".local/share/punt-labs/biff-pi"
        if store.is_symlink():
            raise RuntimeError("Pi: unsafe package directory")
        return cls(store, str(store / f"{version}-{cls._digest(cls.SOURCE)}"))

    @classmethod
    def _digest(cls, path: Path) -> str:
        digest = sha256()
        for name in cls.FILES:
            file = path / name
            if file.is_symlink() or not file.is_file():
                raise RuntimeError("Pi package integrity check failed")
            digest.update(sha256(file.read_bytes()).digest())
        return digest.hexdigest()

    def verify(self, path: Path) -> None:
        """Refuse to replace, run or remove modified packages."""
        if (
            path.parent != self.store
            or not re.fullmatch(
                r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?-[a-f0-9]{64}", path.name
            )
            or path.is_symlink()
            or not self._matches_bundle(path)
        ):
            raise RuntimeError(f"Pi package integrity check failed: {path}")

    @classmethod
    def _matches_bundle(cls, path: Path) -> bool:
        names = {p.name for p in path.iterdir()}
        return names == set(cls.FILES) and path.name.endswith("-" + cls._digest(path))

    def stage(self, target: str) -> None:
        """Publish a complete directory before asking Pi to register it."""
        path = Path(target)
        if target == self.target and not path.exists():
            self.store.mkdir(mode=0o700, parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.store) as temp:
                staged = Path(temp) / path.name
                staged.mkdir(mode=0o700)
                for name in self.FILES:
                    (staged / name).write_bytes((self.SOURCE / name).read_bytes())
                if self._digest(staged) != path.name.rsplit("-", 1)[1]:
                    raise RuntimeError("Pi source changed during installation")
                staged.rename(path)
        self.verify(path)

    def registered(self, inventory: str) -> str:
        """Pi lists the resolved local directory beneath its relative source."""
        matches = self._paths(inventory)
        if not matches:
            return ""
        if len(matches) != 1 or "@punt-labs/biff-pi@" in inventory:
            raise RuntimeError("Pi: multiple Biff registrations; inspect pi list")
        path = matches[0]
        # A missing current directory can be restaged from this wheel. Keep
        # the registration visible so the installer still checks its receipt.
        if str(path) != self.target or os.path.lexists(path):
            self.verify(path)
        return str(path)

    def _paths(self, inventory: str) -> list[Path]:
        paths = (
            Path(line.strip().removesuffix(" (filtered)"))
            for line in inventory.splitlines()
        )
        return [path for path in paths if path.parent == self.store]


@final
class PiInstallation:
    """Inspect only the global Pi directory, never a project's extensions."""

    __slots__ = ("_root",)
    _root: Path

    def __new__(cls) -> Self:
        """Locate the global Pi profile selected by the current environment."""
        self = super().__new__(cls)
        root = Path(os.getenv("PI_CODING_AGENT_DIR", ".pi/agent"))
        self._root = Path.home() / root.expanduser()
        return self

    def available(self, target: str) -> bool:
        """Pi list includes settings entries even when npm failed."""
        if Path(target).is_absolute():
            return (Path(target) / "index.ts").is_file()
        path = self._root / "npm/node_modules/@punt-labs/biff-pi/package.json"
        return NativePackage.metadata(path).get("version") == target.rsplit("@", 1)[1]

    def sources(self, inventory: str, managed: str, *, preflight: bool) -> str:
        """Include the resolved path of relative local packages, once per source."""
        sources: list[str] = []
        for source, installed in self._entries(inventory):
            if preflight:
                self.check_bridge(source, installed)
            sources.append(source)
            if source.startswith(("./", "../", "~/")):
                sources.append(installed)
        return "\n".join(s for s in sources if s not in ("", managed))

    @staticmethod
    def _entries(inventory: str) -> list[tuple[str, str]]:
        entries: list[tuple[str, str]] = []
        for line in inventory.splitlines():
            value = line.strip().removesuffix(" (filtered)")
            if line.startswith("    ") and entries and not entries[-1][1]:
                entries[-1] = (entries[-1][0], value)
            else:
                entries.append((value, ""))
        return entries

    @staticmethod
    def _package_path(source: str, installed: str) -> Path:
        if source.startswith("file:/"):
            try:
                # Python 3.13 accepts remote authorities as double-slash paths.
                authority = urlsplit(source).netloc
                if authority.lower() not in ("", "localhost"):
                    msg = "non-local authority"
                    raise ValueError(msg)
                return Path.from_uri(source.replace(authority, authority.lower(), 1))
            except ValueError:
                raise RuntimeError("Pi: invalid local package file URI") from None
        if source.startswith("/"):
            return Path(source)
        return Path(installed)

    @staticmethod
    def _bridge_free(root: Path) -> bool:
        """Recognize an installed Pi Tools tree, not a version or remote name."""
        if not root.is_absolute():
            return False
        directory = root / "extensions"
        try:
            if not stat.S_ISDIR(directory.stat().st_mode):
                return False
            return PiInstallation._utility_package(root, directory)
        except (FileNotFoundError, NotADirectoryError):
            return False
        except OSError:
            raise RuntimeError(f"Pi: could not inspect {directory}") from None

    @staticmethod
    def _utility_package(root: Path, directory: Path) -> bool:
        manifest = PiInstallation._metadata(root / "package.json")
        match manifest:
            case {
                "name": "@punt-labs/pi-tools",
                "pi": {"extensions": ["extensions" | "./extensions"]},
            }:
                return PiInstallation._utilities_only(directory)
            case _:
                return False

    @staticmethod
    def _utilities_only(directory: Path) -> bool:
        # Missing files or a dangling bridge symlink are not proof of migration.
        entries = tuple(directory.iterdir())
        names = {entry.stem for entry in entries}
        if names.intersection({"biff", "biff-bridge"}):
            return False
        return any(PiInstallation._utility_file(p) for p in entries)

    @staticmethod
    def _utility_file(path: Path) -> bool:
        try:
            return path.suffix == ".ts" and stat.S_ISREG(path.stat().st_mode)
        except FileNotFoundError:
            # A dangling utility link says nothing about the other entries.
            return False

    def migrate(self, undo: list[Callable[[], None]], *, restore: bool) -> None:
        """Move only pi-tools Biff symlinks, keeping relative links intact."""
        for name in ("biff.ts", "biff.js", "biff", "biff-bridge.ts"):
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

    def check_bridge(self, source: str, installed: str) -> None:
        """Match filters by registration, but inspect the resolved package."""
        root = self._package_path(source, installed)
        if not self._is_tools(source, root):
            return
        if self._bridge_free(root) or self._excluded(source):
            return
        raise NativePackage.UserInstallationError(
            "pi: preserved pi config with pi-tools' biff-bridge.ts enabled"
        )

    @staticmethod
    def _is_tools(source: str, root: Path) -> bool:
        if re.search(r"(?:^|/)pi-tools(?:\.git)?(?:@.*)?$", source):
            return True
        PiInstallation._check_access(root)
        try:
            name = NativePackage.name(str(root))
        except RuntimeError:
            logging.getLogger(__name__).warning(
                "Pi: could not inspect %s", root / "package.json"
            )
            return False
        if not name and source.startswith(("git:", "npm:")):
            logging.getLogger(__name__).warning(
                "Pi: could not inspect an installed package; check pi list"
            )
        return name in ("pi-tools", "@punt-labs/pi-tools")

    @staticmethod
    def _check_access(root: Path) -> None:
        if not root.is_absolute():
            return
        try:
            (root / "package.json").stat()
        except (FileNotFoundError, NotADirectoryError):
            return
        except OSError:
            raise RuntimeError(f"Pi: could not inspect {root}") from None

    @staticmethod
    def _metadata(path: Path) -> dict[str, JsonValue]:
        try:
            return NativePackage.metadata(path)
        except RuntimeError:
            raise RuntimeError(f"Pi: could not verify {path}") from None

    def _excluded(self, source: str) -> bool:
        packages = self._metadata(self._root / "settings.json").get("packages")
        if not isinstance(packages, list):
            return False
        for item in packages:
            if item == source:
                return False
            if isinstance(item, dict) and item.get("source") == source:
                return self._disabled(item)
        return False

    @staticmethod
    def _disabled(item: dict[str, JsonValue]) -> bool:
        filters = item.get("extensions")
        return isinstance(filters, list) and (
            not filters or "-extensions/biff-bridge.ts" in filters
        )
