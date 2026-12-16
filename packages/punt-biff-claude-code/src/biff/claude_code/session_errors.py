"""The error a session hook raises when biffd did not confirm an end."""

from __future__ import annotations

__all__ = ["SessionNotEndedError"]


class SessionNotEndedError(RuntimeError):
    """biffd refused the end, or may or may not have taken it.

    Raised after the closer has logged and written the cause to stderr; the hook
    turns it into a non-zero exit status, so a caller that looks at the status
    (a hand run, a test, a wrapper that keeps it) sees that nothing was confirmed.
    This module imports nothing, so the hook's fast entry point can name the error
    without loading biffd's client.
    """
