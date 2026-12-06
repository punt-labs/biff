"""Tell a session that biff cannot read the markers that say whether it is on."""

from __future__ import annotations

import logging
from typing import Self, final

__all__ = ["UnreadableMarkerNote"]

logger = logging.getLogger(__name__)


@final
class UnreadableMarkerNote:
    """The one line a SessionStart hook adds when an enablement marker is unreadable.

    Every gated hook goes quiet then, and a hook's stderr reaches no one, so the
    session is told through its context, naming the path the read failed on.
    """

    _error: OSError  # the failure reading the markers, which names the path

    def __new__(cls, error: OSError) -> Self:
        """Hold the failure that kept biff from reading the markers."""
        self = super().__new__(cls)
        self._error = error
        return self

    def report(self) -> str:
        """Log the failure; return the session's note, or "" when it names no path.

        A failure with no path is the checkout itself going missing (a deleted
        working directory): there is no marker to name, so only the log says it.
        """
        path, reason = self._error.filename, self._error.strerror
        if path is None:
            logger.warning("biff cannot find its checkout: %s", reason)
            return ""
        logger.warning("biff cannot read %s: %s", path, reason)
        return (
            f"biff is not running here: it cannot read {path}: {reason}. "
            "Fix its permissions, then restart Claude Code."
        )
