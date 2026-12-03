"""What every client of biffd raises when an answer is not one it can use."""

from __future__ import annotations

__all__ = ["UnreadableReplyError"]


class UnreadableReplyError(ConnectionError):
    """biffd answered with something this client cannot use.

    A ``ConnectionError``, so a caller that already turns an unreachable biffd
    into a sentence for the person does the same for this one.
    """
