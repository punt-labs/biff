"""Whether biff is on in the checkout a hook runs in, and what else is there."""

from __future__ import annotations

import logging

from biff.wire import _stdlib, git_root

__all__ = [
    "biff_enablement",
    "has_active_session",
    "has_beads",
    "is_biff_enabled",
    "is_lux_enabled",
]

logger = logging.getLogger(__name__)


def biff_enablement() -> bool:
    """Check the enablement markers.

    Raises:
        OSError: A marker's directory cannot be searched.
    """
    return (root := git_root.find_git_root()) is not None and _stdlib.is_enabled(root)


def is_biff_enabled() -> bool:
    """Check the enablement markers; a hook cannot fail a call, so say and be off."""
    try:
        return biff_enablement()
    except OSError as exc:
        logger.warning("biff cannot read %s: %s", exc.filename, exc.strerror)
        return False


def has_beads() -> bool:
    """Check whether beads is available (``.beads/`` exists in git root)."""
    return (root := git_root.find_git_root()) is not None and (root / ".beads").is_dir()


def is_lux_enabled() -> bool:
    """Check whether lux display mode is enabled (delegates to _stdlib)."""
    return (root := git_root.find_git_root()) is not None and _stdlib.is_lux_enabled(
        root
    )


def has_active_session() -> bool:
    """Check whether any biff MCP server session is active."""
    adir = _stdlib.active_dir()
    return adir.is_dir() and any(f.is_file() for f in adir.iterdir())
