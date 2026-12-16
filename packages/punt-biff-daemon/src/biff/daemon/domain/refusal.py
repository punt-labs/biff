"""A frame or connection the daemon refuses, and what it tells the client."""

from __future__ import annotations

import traceback
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from biff.wire.frame_reply import ErrorCode, ReplyError

if TYPE_CHECKING:
    from types import FrameType

__all__ = ["ClientGoneError", "HandshakeRefusedError", "RefusalError"]


# Not frozen: raising sets ``__traceback__``, which a frozen dataclass rejects.
@dataclass(eq=False)
class RefusalError(Exception):
    """The daemon refuses a frame; ``reply_error`` is what the client sees."""

    reply_error: ReplyError

    @classmethod
    def of(cls, code: ErrorCode, message: str) -> Self:
        """Return the refusal *code* with an actionable *message*."""
        return cls(ReplyError(code=code, message=message))

    @staticmethod
    def place_of(failure: BaseException) -> str:
        """Return *failure*'s kind and the line that raised it, never its text.

        For biffd's log: the text of an unexpected failure may quote a setting
        such as a relay URL.  A failure that was never raised has no line.
        """
        last = deque(traceback.walk_tb(failure.__traceback__), maxlen=1)
        spot = next(map(RefusalError._spot, last), "an unknown place")
        return f"{type(failure).__name__} at {spot}"

    @staticmethod
    def _spot(step: tuple[FrameType, int]) -> str:
        frame, line = step
        return f"{frame.f_code.co_filename}:{line}"

    def __str__(self) -> str:
        """Return the message the client sees."""
        return self.reply_error.message


@dataclass(eq=False)
class HandshakeRefusedError(Exception):
    """The handshake failed; the connection closes with *reason*, changing no state."""

    reason: str

    def __str__(self) -> str:
        """Return the reason."""
        return self.reason


class ClientGoneError(Exception):
    """An event could not be written because the client had already left.

    It is not a relay error: the arrival poll ends quietly, and nothing is
    announced to a connection that is gone.
    """
