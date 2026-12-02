"""The opening line of a talk invite: held until the accept, reported once."""

from __future__ import annotations

import asyncio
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

    __slots__ = ("_held", "_hold", "_sending", "_sent")

    _held: str
    _hold: int
    _sending: str
    _sent: str

    def __new__(cls) -> Self:
        """Create an empty opening: nothing held, nothing to report."""
        self = super().__new__(cls)
        self._held = ""
        self._hold = 0
        self._sending = ""
        self._sent = ""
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
        """Drop the held line; a send in flight still settles.

        An accept that carries its own line supersedes the held one, but the
        same partner may already be getting a line sent: that send must still
        report, or be held again, rather than vanish.
        """
        self._held = ""

    def clear(self) -> None:
        """Forget every line and settle no send in flight: the talk is over."""
        self._hold += 1
        self._held = self._sending = self._sent = ""

    def take_sent(self) -> str:
        """Return the line sent since the last report, once."""
        line, self._sent = self._sent, ""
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
        read; a cancelled send does too.  Any other error is a bug: the line is
        dropped, so it cannot fail every later read, and the error propagates.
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
        except asyncio.CancelledError:
            self._settle(hold, held=line)
            raise
        except Exception:
            self._settle(hold)
            raise
        else:
            self._settle(hold, sent=line)

    def _settle(self, hold: int, *, held: str = "", sent: str = "") -> None:
        if hold != self._hold:
            return
        self._sending = ""
        self._held = held
        if sent:
            self._sent = sent
