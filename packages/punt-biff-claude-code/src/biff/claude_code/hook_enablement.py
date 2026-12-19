"""Whether biff is on in the checkout a hook runs in, and what else is there."""

from __future__ import annotations

import logging
from pathlib import Path

from biff.wire import _stdlib, git_root

__all__ = [
    "biff_enablement",
    "has_active_session",
    "is_biff_enabled",
    "is_lux_enabled",
]

logger = logging.getLogger(__name__)


def _root(cwd: Path | None) -> Path | None:
    return git_root.find_git_root() if cwd is None else git_root.find_git_root(cwd)


def biff_enablement(cwd: Path | None = None) -> bool:
    """Check the enablement markers.

    Raises:
        OSError: A marker's directory cannot be searched.
    """
    if cwd is None:
        return _stdlib.is_enabled(git_root.find_git_root())
    # A service's PATH says nothing about the invoking harness's install.
    return (root := _root(cwd)) is not None and _stdlib.effective_marker(root)[0]


def is_biff_enabled() -> bool:
    """Check the enablement markers; a hook cannot fail a call, so say and be off."""
    try:
        return biff_enablement()
    except OSError as exc:
        logger.warning("biff cannot read %s: %s", exc.filename, exc.strerror)
        return False


def is_lux_enabled(cwd: Path | None = None) -> bool:
    """Check whether lux display mode is enabled (delegates to _stdlib)."""
    return (root := _root(cwd)) is not None and _stdlib.is_lux_enabled(root)


def has_active_session() -> bool:
    """Check whether any biff MCP server session is active."""
    adir = _stdlib.active_dir()
    return adir.is_dir() and any(f.is_file() for f in adir.iterdir())
