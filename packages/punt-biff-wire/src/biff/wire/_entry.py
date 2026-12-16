"""A path asked about without following a final symlink or hiding a failure."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["Entry"]


@dataclass(frozen=True, slots=True)
class Entry:
    """One directory entry, inspected with ``lstat``.

    ``Path.exists(follow_symlinks=False)`` and ``Path.is_file`` answer ``False``
    for any ``OSError`` on Python 3.14, so a directory biff cannot search reads
    as "nothing there". Here only a missing entry or a missing parent reads as
    absent; any other failure, ``PermissionError`` included, reaches the caller.

    Both properties raise ``OSError`` when the filesystem cannot answer for a
    reason other than absence.
    """

    path: Path

    @property
    def exists(self) -> bool:
        """Return whether the entry is there, a dangling symlink included."""
        return self._mode() is not None

    @property
    def is_file(self) -> bool:
        """Return whether the entry is a regular file, never a link to one."""
        mode = self._mode()
        return mode is not None and stat.S_ISREG(mode)

    def _mode(self) -> int | None:
        try:
            return os.lstat(self.path).st_mode
        except (FileNotFoundError, NotADirectoryError):
            return None
