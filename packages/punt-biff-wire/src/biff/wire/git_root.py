"""Find the root of the git checkout a path lies in."""

from __future__ import annotations

from pathlib import Path

__all__ = ["find_git_root"]


def find_git_root(start: Path | None = None) -> Path | None:
    """Walk up from *start* (default: cwd) to find the git repo root."""
    path = (start or Path.cwd()).resolve()
    for parent in (path, *path.parents):
        if (parent / ".git").exists():
            return parent
    return None
