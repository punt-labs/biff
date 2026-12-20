"""Read package metadata without activating a native plugin."""

from __future__ import annotations

import os
from pathlib import Path
from typing import final

from pydantic import JsonValue, TypeAdapter

__all__ = ["NativePackage"]


@final
class NativePackage:
    """Read package identity from a checkout or one of its entry points."""

    @staticmethod
    def metadata(path: Path) -> dict[str, JsonValue]:
        """Read an optional package or host settings file."""
        try:
            return TypeAdapter(dict[str, JsonValue]).validate_json(path.read_bytes())
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise RuntimeError("Cannot verify local plugin metadata") from None

    @staticmethod
    def name(source: str) -> str:
        """Identify a local package from an absolute path or a file URL."""
        if not source.startswith(("/", "file:/")):
            return ""
        try:
            path = Path.from_uri(source) if source.startswith("file:") else Path(source)
            path = path.resolve()
            candidates = path.parents if path.is_file() else (path,)
            for root in candidates:
                manifest = root / "package.json"
                if manifest.is_file():
                    return str(NativePackage.metadata(manifest).get("name", ""))
        except (OSError, ValueError):
            raise RuntimeError("Cannot verify local plugin package metadata") from None
        return ""

    @classmethod
    def opencode_pin(
        cls, configured: str, listed: str, target: str, *, rollback: bool
    ) -> str:
        """Reconcile native configuration with the loaded or installed package."""
        if (
            not listed
            and configured == target
            and (rollback or cls.opencode_installed(configured))
        ):
            return configured
        if configured not in ("", listed):
            raise RuntimeError(
                "opencode: preserve user installation; inventory differs"
            )
        return listed

    @classmethod
    def opencode_installed(cls, target: str) -> bool:
        """Check files when a new standalone server has not loaded its plugins yet."""
        cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
        versions = cache / "opencode/npm" / target
        name, version = target.rsplit("@", 1)
        return any(
            cls._complete(directory / "node_modules" / name, name, version)
            for directory in versions.glob("*")
            if directory.name.isdecimal() and not directory.is_symlink()
        )

    @classmethod
    def _complete(cls, root: Path, name: str, version: str) -> bool:
        package = cls.metadata(root / "package.json")
        if package.get("name") != name or package.get("version") != version:
            return False
        exports = package.get("exports")
        return isinstance(exports, dict) and all(
            cls._entry(root, exports.get(key)) for key in (".", "./tui", "./rpc")
        )

    @staticmethod
    def _entry(root: Path, entry: JsonValue) -> bool:
        if not isinstance(entry, str) or not entry.startswith("./"):
            return False
        path = (root / entry).resolve()
        return path.is_relative_to(root.resolve()) and path.is_file()
