"""The opening line of a talk invite: held until the accept, reported once."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.relay_errors import RELAY_ERRORS
from biff.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Coroutine

__all__ = ["TalkOpening"]

logger = logging.getLogger(__name__)


@final
class TalkOpening:
    """An invite's opening line, from the invite to the read that reports it.

    An invite carries no text, so the line is *held* until the partner
    accepts.  A send takes the line when it starts and marks it *sending*
    until the publish settles.  Each hold is numbered, and a send settles only the hold
    it took its line from: a send that finishes after the talk ended, or after
    a new invite, neither restores nor reports the old line.
    """

    __slots__ = ("_failed", "_held", "_hold", "_sending", "_sent", "_superseded")

    _held: str
    _hold: int
    _sending: str
    _sent: str
    _failed: str
    _superseded: bool

    def __new__(cls) -> Self:
        """Create an empty opening: nothing held, nothing to report."""
        self = super().__new__(cls)
        self._held = ""
        self._hold = 0
        self._sending = ""
        self._sent = ""
        self._failed = ""
        self._superseded = False
        return self

    @property
    def held(self) -> str:
        """The line still waiting to be sent; empty when none is owed."""
        return self._held

    @property
    def hold_number(self) -> int:
        """The current hold's number: it changes when the talk ends or is replaced."""
        return self._hold

    @property
    def sending(self) -> str:
        """The line being published now; empty when no send is in flight."""
        return self._sending

    def hold(self, line: str) -> None:
        """Hold *line* for a new invite, forgetting any earlier line."""
        self.clear()
        self._held = line[:MAX_BODY_LEN]

    def forget_held(self) -> None:
        """Drop the held line: an accept of theirs carried its own first line.

        A send already in flight still settles and reports, but it is never
        held again: if it fails, the line is reported as not sent, so a talk
        gets at most one opening line.
        """
        self._held = ""
        self._superseded = bool(self._sending)

    def clear(self) -> None:
        """Forget every line and settle no send in flight: the talk is over."""
        self._hold += 1
        self._held = self._sending = self._sent = self._failed = ""
        self._superseded = False

    def take_sent(self) -> str:
        """Return the line sent since the last report, once."""
        line, self._sent = self._sent, ""
        return line

    def take_failed(self) -> str:
        """Return the line dropped unsent since the last report, once."""
        line, self._failed = self._failed, ""
        return line

    def send(
        self, publish: Callable[[str], Awaitable[None]]
    ) -> Coroutine[object, object, None]:
        """Return a coroutine that sends the held line once, for this hold only.

        The hold is fixed now and the line taken when the coroutine starts: a
        send that starts after the talk ended, or after a new invite, finds
        another hold and sends nothing, and one cancelled before it starts
        leaves the line held.  Of two sends for one hold, the first to start
        takes the line.  An unreachable relay holds the line again for the next
        read; a cancelled, closed or interrupted send does too, unless an accept
        superseded the line meanwhile.  Any other error is a bug: the line is
        dropped, so it cannot fail every later read, and the error propagates.
        A dropped line is reported once by :meth:`take_failed`.
        """
        return self._publish(self._hold, publish)

    async def _publish(
        self, hold: int, publish: Callable[[str], Awaitable[None]]
    ) -> None:
        line = self._held
        if not line or hold != self._hold:  # nothing owed, or another talk's
            return
        self._held, self._sending = "", line
        try:
            await publish(line)
        except RELAY_ERRORS as exc:
            logger.info("talk opening not sent: %s", type(exc).__name__)
            self._settle(hold, held=line)
        except Exception:
            self._settle(hold, failed=line)
            raise
        except BaseException:  # cancelled, or closed or interrupted at shutdown
            self._settle(hold, held=line)
            raise
        else:
            self._settle(hold, sent=line)

    def _settle(
        self, hold: int, *, held: str = "", sent: str = "", failed: str = ""
    ) -> None:
        if hold != self._hold:
            return
        if self._superseded:  # never held again: report it as not sent
            held, failed = "", failed or held
        self._sending, self._held, self._superseded = "", held, False
        self._sent = sent or self._sent
        self._failed = failed or self._failed
