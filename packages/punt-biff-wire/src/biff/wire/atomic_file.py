"""Replace a file's content in one step, so a reader never sees half a write."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["AtomicFile"]


@final
class AtomicFile:
    """A file whose content is replaced whole, through a temporary file."""

    __slots__ = ("_path",)

    _path: Path

    def __new__(cls, path: Path) -> Self:
        """Name the file to write at *path*."""
        self = super().__new__(cls)
        self._path = path
        return self

    def write(self, content: str) -> None:
        """Atomically write *content* using temp-file-then-replace.

        Creates parent directories if needed. On failure, the temp file
        is cleaned up and the original file is left untouched.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(content)
            tmp.replace(self._path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def write_if_changed(self, content: str) -> None:
        """Replace the file with *content* unless it already holds *content*.

        An identical rewrite is skipped: it would wake whatever watches the file.
        """
        try:
            current = self._path.read_text()
        except FileNotFoundError:
            current = None
        if current != content:
            self.write(content)
