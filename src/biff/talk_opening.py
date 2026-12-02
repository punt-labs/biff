"""The opening line of a talk invite: held until the accept, reported once."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.relay_errors import RELAY_ERRORS
from biff.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

__all__ = ["TalkOpening"]

logger = logging.getLogger(__name__)


@final
class TalkOpening:
    """An invite's opening line, from the invite to the read that reports it.

    An invite carries no text, so the line is *held* until the partner
    accepts.  Each hold is numbered, and a send settles only the hold it took
    its line from: a send that finishes after the talk ended, or after a new
    invite, neither restores nor reports the old line.
    """

    __slots__ = ("_held", "_hold", "_sent")

    _held: str
    _hold: int
    _sent: str

    def __new__(cls) -> Self:
        """Create an empty opening: nothing held, nothing to report."""
        self = super().__new__(cls)
        self._held = ""
        self._hold = 0
        self._sent = ""
        return self

    @property
    def held(self) -> str:
        """The line still waiting to be sent; empty when none is owed."""
        return self._held

    def hold(self, line: str) -> None:
        """Hold *line* for a new invite, forgetting any earlier line."""
        self.clear()
        self._held = line[:MAX_BODY_LEN]

    def clear(self) -> None:
        """Forget both lines and settle no send still running: the talk ended."""
        self._hold += 1
        self._held = ""
        self._sent = ""

    def take_sent(self) -> str:
        """Return the line sent since the last report, once."""
        line, self._sent = self._sent, ""
        return line

    async def send(self, publish: Callable[[str], Awaitable[None]]) -> None:
        """Send the held line once through *publish*; hold it again if that fails.

        The line is taken before the publish, so an accept and a read running
        at once cannot both send it.  A relay that cannot be reached is
        expected and only logged; any other error propagates, with the line
        held again for the next read either way.
        """
        line, hold = self._held, self._hold
        if not line:
            return
        self._held = ""
        sent = False
        try:
            await publish(line)
            sent = True
        except RELAY_ERRORS as exc:
            logger.info("talk opening not sent: %s", type(exc).__name__)
        finally:
            if hold == self._hold:
                self._settle(line, sent=sent)

    def _settle(self, line: str, *, sent: bool) -> None:
        if sent:
            self._sent = line
        else:
            self._held = line
