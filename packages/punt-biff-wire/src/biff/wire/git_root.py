"""Find the root of the git checkout a path lies in."""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

__all__ = ["find_git_root"]


def _ceilings(start: Path) -> frozenset[Path]:
    """Directories git discovery refuses to climb into; *start* is exempt."""
    entries = os.environ.get("GIT_CEILING_DIRECTORIES", "").split(os.pathsep)
    return {Path(entry).resolve() for entry in entries if entry} - {start}


def _ancestors(start: Path) -> Iterator[Path]:
    """Yield *start* then its parents, stopping before any ceiling."""
    ceilings = _ceilings(start)
    for parent in (start, *start.parents):
        if parent in ceilings:
            return
        yield parent


def find_git_root(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find the git repo root.

    Honors ``GIT_CEILING_DIRECTORIES`` like the git CLI: discovery stops
    at the listed directories without consulting their ``.git`` or
    climbing higher (a ceiling equal to *start* itself is ignored).
    """
    path = (start or Path.cwd()).resolve()
    for parent in _ancestors(path):
        if (parent / ".git").exists():
            return parent
    return None
