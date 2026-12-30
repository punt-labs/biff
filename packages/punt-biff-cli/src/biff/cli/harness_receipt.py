"""Bind Biff installer receipts to a single native configuration."""

from __future__ import annotations

import contextlib
import json
import os
import re
import stat
from hashlib import sha256
from pathlib import Path
from typing import Self, final

from pydantic import TypeAdapter

from biff.wire.atomic_file import AtomicFile

__all__ = ["HarnessReceipt"]


@final
class HarnessReceipt:
    """Evidence of ownership for one user configuration."""

    __slots__ = ("_created", "_name", "_path", "_scope")

    _created: bool

    _name: str
    _path: Path
    _scope: str

    def __new__(cls, name: str) -> Self:
        """Capture the configuration paths in effect for this host."""
        self = super().__new__(cls)
        self._name = name
        self._created = False
        self._path = Path.home() / ".punt-labs/biff/plugins" / f"{name}.json"
        self._scope = self._configuration()
        return self

    def _configuration(self) -> str:
        """Bind ownership to resolved host paths without storing their contents."""
        home = Path.home()
        config = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local/share")
        roots = {
            "claude": (os.getenv("CLAUDE_CONFIG_DIR", home / ".claude"),),
            "pi": (os.getenv("PI_CODING_AGENT_DIR", home / ".pi/agent"),),
            "devin": (config / "devin", data / "devin", os.getenv("DEVIN_HOME")),
            "opencode": (
                config / "opencode",
                os.getenv("OPENCODE_CONFIG_DIR"),
                os.getenv("OPENCODE_CONFIG"),
            ),
        }[self._name]
        paths = [
            str((home / Path(p).expanduser()).resolve()) if p else None for p in roots
        ]
        return sha256(json.dumps(paths).encode()).hexdigest()

    def check_scope(self) -> None:
        """Refuse to operate on a different configuration than the one recorded."""
        if self._configuration() != self._scope:
            raise RuntimeError(f"{self._name}: configuration changed; restore it first")

    @staticmethod
    def devin_entry(inventory: str, source: str) -> str:
        """Require one unambiguous local Biff registration with an exact source."""
        rows = [
            line
            for line in inventory.splitlines()
            if re.search(r"(?i)(?<![\w-])biff(?![\w-])", line)
        ]
        if len(rows) > 1:
            raise RuntimeError("Devin: multiple Biff sources; check devin plugins list")
        if not rows:
            return ""
        row = rows[0]
        if not re.search(r"(?i)\blocal\b", row):
            return row
        if source not in row.split():
            raise RuntimeError(
                "Devin: cannot confirm Biff source; inspect devin plugins info biff"
            )
        return row

    def owned(self) -> str:
        """Match only receipts written for this package and user scope."""
        self.check_scope()
        if self._path.parent.is_symlink():
            raise RuntimeError(f"Unsafe receipt directory: {self._path.parent}")
        try:
            info = self._path.lstat()
        except FileNotFoundError:
            return ""
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError(f"Unsafe receipt: {self._path}")
        try:
            data = TypeAdapter(dict[str, str]).validate_json(self._path.read_bytes())
        except ValueError:
            raise RuntimeError(f"Invalid receipt: {self._path}") from None
        target = data.get("target", "")
        if not target or data != self._entry(target):
            raise RuntimeError(f"{self._name}: invalid receipt for this configuration")
        return target

    def require_target(self, expected: str) -> None:
        """Explain a mismatch without exposing arbitrary receipt data."""
        owned = self.owned()
        if owned == expected:
            return
        current, wanted = self._version(owned), self._version(expected)
        detail = (
            "different package source or contents"
            if current == wanted
            else f"recorded {current}, expected {wanted}"
        )
        raise RuntimeError(
            f"{self._name}: receipt differs from this release ({detail}). "
            f"Preview repair: biff install --plugins {self._name} --dry-run"
        )

    @staticmethod
    def _version(target: str) -> str:
        match = re.search(r"(?:^|@|/|github-)(\d+\.\d+\.\d+)(?:$|[-+])", target)
        return match[1] if match else "different source"

    def _entry(self, target: str) -> dict[str, str]:
        return {"host": self._name, "target": target, "configuration": self._scope}

    def record(self, target: str) -> None:
        """Persist ownership separately for each selected host."""
        if target:
            with contextlib.suppress(FileExistsError):
                self._path.parent.mkdir(mode=0o700, parents=True)
                self._created = True
            AtomicFile(self._path).write_if_changed(json.dumps(self._entry(target)))
        else:
            self._path.unlink(missing_ok=True)
            if self._created:
                with contextlib.suppress(OSError):
                    self._path.parent.rmdir()
