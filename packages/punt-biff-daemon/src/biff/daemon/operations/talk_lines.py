"""A session's outgoing talk lines: one outbox per talk, and what became of each."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.talk_outbox import LineReports, Outbox

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from biff.daemon.operations.talk_outbox import LinePublish, Ready

__all__ = ["TalkLines"]


@final
class TalkLines:
    """The current talk's outbox, and the reports of every talk's lines.

    Each talk gets its own outbox, so no line of one talk reaches the partner
    of the next.  The outboxes share one lock, so a new talk's line waits for
    the last talk's line still in flight, and one line is in flight at a time.
    The reports outlive the talks: a reply or a read still says what became of
    a line whose talk has ended.
    """

    __slots__ = ("_lock", "_outbox", "_publish", "_reports")

    _publish: LinePublish
    _reports: LineReports
    _lock: asyncio.Lock
    _outbox: Outbox

    def __new__(cls, publish: LinePublish) -> Self:
        """Create the lines of a session that sends each one with *publish*."""
        self = super().__new__(cls)
        self._publish = publish
        self._reports = LineReports()
        self._lock = asyncio.Lock()
        self._outbox = Outbox(self._reports, self._lock)
        return self

    @property
    def outbox(self) -> Outbox:
        """The current talk's queue of outgoing lines."""
        return self._outbox

    @property
    def reports(self) -> LineReports:
        """What became of this session's lines, until a reply or a read takes it."""
        return self._reports

    def renew(self) -> None:
        """Start the next talk's outbox; the last talk's waiting lines are not sent.

        A line of the last talk still in flight reports what its publish did.
        """
        self._outbox.close()
        self._outbox = Outbox(self._reports, self._lock)

    def sending(self, ready: Ready = lambda: True) -> Coroutine[object, object, None]:
        """Return a coroutine that sends the current talk's waiting lines.

        The outbox is fixed when this is called, not when the coroutine runs:
        if the talk ends first, its closed outbox sends nothing, and no later
        talk's lines go early.  It waits for a drain already under way, then
        sends what that drain left.
        """
        return self._outbox.drain(self._publish, ready)

    def sending_if_free(
        self, ready: Ready = lambda: True
    ) -> Coroutine[object, object, None]:
        """Return :meth:`sending`'s coroutine, which skips a busy session.

        The drain or accept under way is followed by a drain of its own talk.
        """
        return self._outbox.drain_if_free(self._publish, ready)
