"""Install the wheel's Pi extension through Pi's local package manager."""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, ClassVar, Self, final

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
            or {p.name for p in path.iterdir()} != set(self.FILES)
            or not path.name.endswith("-" + self._digest(path))
        ):
            raise RuntimeError(f"Pi package integrity check failed: {path}")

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

    @staticmethod
    def sources(inventory: str, managed: str) -> str:
        """Include the resolved path of relative local packages, once per source."""
        sources: list[str] = []
        relative = False
        for line in inventory.splitlines():
            source = line.strip().removesuffix(" (filtered)")
            if line.startswith("    "):
                if not relative:
                    continue
            else:
                relative = source.startswith(("./", "../", "~/"))
            if source != managed:
                sources.append(source)
        return "\n".join(sources)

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

    def check_bridge(self, source: str, name: str) -> None:
        """Require a confirmed per-extension exclusion for an existing pi-tools."""
        if name not in ("pi-tools", "@punt-labs/pi-tools") and not re.search(
            r"(?:^|/)pi-tools(?:\.git)?(?:@.*)?$", source
        ):
            return
        packages = NativePackage.metadata(self._root / "settings.json").get("packages")
        if isinstance(packages, list) and any(
            self._disabled(p, source) for p in packages
        ):
            return
        raise NativePackage.UserInstallationError(
            "pi: preserved pi config with pi-tools' biff-bridge.ts enabled"
        )

    @staticmethod
    def _disabled(item: JsonValue, source: str) -> bool:
        if not isinstance(item, dict) or item.get("source") != source:
            return False
        filters = item.get("extensions")
        return isinstance(filters, list) and (
            not filters or "-extensions/biff-bridge.ts" in filters
        )
