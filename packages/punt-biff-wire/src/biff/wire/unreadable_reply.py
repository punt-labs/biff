"""What every client of biffd raises when an answer is not one it can use."""

from __future__ import annotations

from typing import Self

from biff.wire.unloggable import UnloggableError

__all__ = ["UnreadableReplyError"]


class UnreadableReplyError(UnloggableError, ConnectionError):
    """biffd answered with something this client cannot use.

    A ``ConnectionError``, so a caller that already turns an unreachable biffd
    into a sentence for the person does the same for this one.  The text biffd
    sent can be another user's talk lines, so a log carries a code, not it.
    """

    _log_code = "biffd sent an answer this client cannot read"

    # The reason, then biffd's text; both empty when raised without them.
    _parts: tuple[str, str] = ("", "")

    @classmethod
    def carrying(cls, reason: str, taken: str) -> Self:
        """Say *reason*, then *taken*: the text biffd sent beside the answer.

        biffd takes lines and reports off the session before it answers, so
        when the answer cannot be read, its text is the only place they remain.
        """
        error = cls(f"{reason}\n\n{taken}" if taken else reason)
        error._parts = (reason, taken)
        return error

    @property
    def reason(self) -> str:
        """Why the answer could not be used, without biffd's text."""
        return self._parts[0] or str(self)

    @property
    def taken(self) -> str:
        """The text biffd sent beside the answer; empty when there was none."""
        return self._parts[1]
