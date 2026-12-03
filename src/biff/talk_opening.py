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
    until the publish settles.  Every line is in exactly one place: held,
    sending, waiting in a report, or taken by an accept in flight
    (:meth:`take_held`), which names it in its reply or reports it here.
    Ending the talk reports a line still in flight as one that may not have
    reached them, and a line still held as one that was *unposted*: it never
    left, so it is not a claim about what the partner saw.  Both are reported
    at once; a send that settles after its talk ended changes nothing.  A
    report the last talk left untaken moves, when a new talk starts, to the
    *earlier* reports, so it is never named as the new talk's line: one that
    may not have reached its partner, one that was never sent to it, or one
    that went.
    A line the user typed into a live talk that a cancellation kept from
    leaving is reported as *unsent*.
    """

    __slots__ = (
        "_earlier",
        "_earlier_sent",
        "_earlier_unposted",
        "_failed",
        "_held",
        "_hold",
        "_sending",
        "_sent",
        "_superseded",
        "_unposted",
        "_unsent",
    )

    _held: str
    _hold: int
    _sending: str
    _sent: str
    _failed: tuple[str, ...]
    _earlier: tuple[str, ...]
    _earlier_sent: tuple[str, ...]
    _earlier_unposted: tuple[str, ...]
    _unposted: tuple[str, ...]
    _unsent: tuple[str, ...]
    _superseded: bool

    def __new__(cls) -> Self:
        """Create an empty opening: nothing held, nothing to report."""
        self = super().__new__(cls)
        self._held = ""
        self._hold = 0
        self._sending = ""
        self._sent = ""
        self._failed = ()
        self._earlier = ()
        self._earlier_sent = ()
        self._earlier_unposted = ()
        self._unposted = ()
        self._unsent = ()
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
        """Start a talk by invite, holding *line* until they accept."""
        self.clear()
        self.start()
        self._held = line[:MAX_BODY_LEN]

    def start(self) -> None:
        """Start a new talk: the last talk's untaken reports become earlier ones.

        A sent report still waiting reached the last talk's partner: it is
        named as that talk's, never as this one's.  A typed line that may not
        have been sent joins the earlier lines that may not have reached it; a
        line that never left stays one that was never sent.
        """
        self._earlier = (*self._earlier, *self._failed, *self._unsent)
        self._failed = self._unsent = ()
        self._earlier_unposted = (*self._earlier_unposted, *self._unposted)
        self._unposted = ()
        if self._sent:
            self._earlier_sent = (*self._earlier_sent, self._sent)
        self._sent = ""

    @staticmethod
    def same_line(held: str, line: str) -> bool:
        """Whether *line* is *held* once cut to the body limit, as a hold cuts it."""
        return held == line[:MAX_BODY_LEN]

    def take_held(self) -> str:
        """Hand the held line to an accept that sends it itself, and return it.

        A send already in flight is overtaken: it still settles, but it is
        never held again, so the held line is sent at most once.  A line
        already on its way may reach them ahead of the accept's own line.
        """
        line, self._held = self._held, ""
        self._superseded = bool(self._sending)
        return line

    def give_back(self, line: str) -> None:
        """Hold again the line :meth:`take_held` took, for an accept that never went.

        The invite is out again, so the line waits for their accept as before,
        and a send in flight is no longer overtaken: if the relay refuses it,
        its line is held again too.  Only an accept of the same hold gives back.
        """
        self._held = line
        self._superseded = False

    def report_failed(self, line: str, *, earlier: bool = False) -> None:
        """Report *line* as one that may not have reached them; empty is ignored.

        *earlier* marks a line whose talk is over and another may have begun.
        """
        if not line:
            return
        if earlier:
            self._earlier = (*self._earlier, line)
        else:
            self._failed = (*self._failed, line)

    def report_unposted(self, line: str, *, earlier: bool = False) -> None:
        """Report *line* as one that never left; empty is ignored.

        *earlier* marks a line whose talk is over and another may have begun.
        """
        if not line:
            return
        if earlier:
            self._earlier_unposted = (*self._earlier_unposted, line)
        else:
            self._unposted = (*self._unposted, line)

    def report_unsent(self, line: str) -> None:
        """Report a line typed into a live talk that never left; empty is ignored."""
        if line:
            self._unsent = (*self._unsent, line)

    def clear(self) -> None:
        """End the talk: a line held or in flight is reported now, once.

        The held line never left, so it is reported as unposted, not failed.
        Reports not yet taken survive.  A send still in flight settles later
        without effect: its line was reported here.
        """
        self._hold += 1
        self.report_unposted(self._held)
        self.report_failed(self._sending)
        self._held = self._sending = ""
        self._superseded = False

    def take_sent(self) -> str:
        """Return the line sent since the last report, once."""
        line, self._sent = self._sent, ""
        return line

    def take_failed(self) -> tuple[str, ...]:
        """Return the lines that may not have reached them since the last report."""
        lines, self._failed = self._failed, ()
        return lines

    def take_earlier(self) -> tuple[str, ...]:
        """Return an earlier talk's lines that may not have reached its partner."""
        lines, self._earlier = self._earlier, ()
        return lines

    def take_earlier_sent(self) -> tuple[str, ...]:
        """Return an earlier talk's first lines that went to its partner, once."""
        lines, self._earlier_sent = self._earlier_sent, ()
        return lines

    def take_unposted(self) -> tuple[str, ...]:
        """Return the lines the talk ended before they were sent, once."""
        lines, self._unposted = self._unposted, ()
        return lines

    def take_earlier_unposted(self) -> tuple[str, ...]:
        """Return an earlier talk's lines that never went to its partner, once."""
        lines, self._earlier_unposted = self._earlier_unposted, ()
        return lines

    def take_unsent(self) -> tuple[str, ...]:
        """Return the typed lines a cancellation kept from leaving, once."""
        lines, self._unsent = self._unsent, ()
        return lines

    def send(
        self, publish: Callable[[str], Awaitable[None]]
    ) -> Coroutine[object, object, None]:
        """Return a coroutine that sends the held line once, for this hold only.

        The hold is fixed now and the line taken when the coroutine starts: a
        send that starts after the talk ended, or after a new invite, finds
        another hold and sends nothing, and one cancelled before it starts
        leaves the line held.  Of two sends for one hold, the first to start
        takes the line.  An unreachable relay holds the line again for the next
        read, unless an accept overtook the line meanwhile.  A send cancelled,
        closed or interrupted inside the publish is not held again: the relay
        may have queued the frame already, and a second send would repeat it.
        Any other error is a bug: the line is dropped, so it cannot fail every
        later read, and the error propagates.  A dropped line is reported once
        by :meth:`take_failed`.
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
            logger.info("talk opening not sent: %s: %s", type(exc).__name__, exc)
            self._settle(hold, held=line)
        except BaseException:  # a bug, or cancelled, closed or interrupted
            logger.info("talk opening cut off, may not have been sent: %s", line)
            self._settle(hold, failed=line)
            raise
        else:
            self._settle(hold, sent=line)

    def _settle(
        self, hold: int, *, held: str = "", sent: str = "", failed: str = ""
    ) -> None:
        if hold != self._hold:  # the end already reported this line
            return
        if self._superseded:  # overtaken by an accept: never held again
            self.report_unposted(held)  # the relay refused it: it never left
            held = ""
        self._sending, self._held, self._superseded = "", held, False
        self._sent = sent or self._sent
        self.report_failed(failed)
