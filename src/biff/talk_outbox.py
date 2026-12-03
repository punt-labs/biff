"""The lines a talk owes its partner: sent in order, each reported exactly once.

Every line a session means to send in a talk, its invite's first line
included, joins the talk's :class:`Outbox`.  Only :meth:`Outbox.drain` sends,
one line at a time and in order, so no line overtakes another.  Every outbox of
a session shares one lock, so a line of a new talk waits for one of the last
talk still in flight.  The drain decides each line's outcome, and
:meth:`Outbox.close` decides it for the lines the talk ended before; every
outcome lands in :class:`LineReports`, where a reply or a read takes it once.
"""

from __future__ import annotations

import logging
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.line_report import LineReport
from biff.relay_errors import RELAY_ERRORS
from biff.talk_frame import Handoff, TalkFrame
from biff.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    import asyncio
    from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable

    from biff.line_report import LineOutcome

__all__ = ["LinePublish", "LineReports", "Outbox", "Outgoing"]

logger = logging.getLogger(__name__)

type LinePublish = Callable[[Outgoing, Handoff], Awaitable[None]]
type Ready = Callable[[], bool]  # whether the talk's lines may go now
"""Sends one line, marking the handoff once the frame reaches the connection."""


@final
@dataclass(frozen=True, slots=True, eq=False)
class Outgoing:
    """One line queued for a partner.

    Compared by identity: the same text typed twice is two lines, each with its
    own report.
    """

    line: str
    partner: str
    key: str

    def report(self, outcome: LineOutcome) -> LineReport:
        """Return this line's report with *outcome*."""
        return LineReport(line=self.line, partner=self.partner, outcome=outcome)


@final
class LineReports:
    """The outcomes of a session's lines, kept until a reply or a read takes them.

    They outlive the talk that sent them: each report names its partner, so a
    read in a later talk says which talk a line belonged to.  A call that
    claims its lines takes their reports itself; a read leaves them alone.
    """

    __slots__ = ("_claimed", "_settled")

    _settled: list[tuple[Outgoing, LineReport]]
    _claimed: set[Outgoing]

    def __new__(cls) -> Self:
        """Create an empty set of reports."""
        self = super().__new__(cls)
        self._settled = []
        self._claimed = set()
        return self

    def claim(self, entries: Iterable[Outgoing]) -> None:
        """Keep the reports of *entries* for :meth:`take_for`, away from reads."""
        self._claimed.update(entries)

    def release(self, entries: Iterable[Outgoing]) -> None:
        """Give *entries*' reports back to the next read that takes them."""
        self._claimed.difference_update(entries)

    def record(self, entry: Outgoing, outcome: LineOutcome) -> None:
        """Record that *entry* settled with *outcome*."""
        self._settled.append((entry, entry.report(outcome)))

    def take(self) -> tuple[LineReport, ...]:
        """Return every unclaimed report not yet taken, in the order they settled."""
        claimed = self._claimed
        taken = [pair for pair in self._settled if pair[0] not in claimed]
        self._settled = [pair for pair in self._settled if pair[0] in claimed]
        return tuple(report for _, report in taken)

    def take_for(self, entries: Iterable[Outgoing]) -> tuple[LineReport, ...]:
        """Return the reports of *entries* only, leaving every other report."""
        mine = tuple(entries)
        taken = [pair for pair in self._settled if pair[0] in mine]
        self._settled = [pair for pair in self._settled if pair[0] not in mine]
        return tuple(report for _, report in taken)


@final
class Outbox:
    """One talk's queue of outgoing lines.

    A line waits here until a drain sends it.  A line the relay refuses, or
    whose publish is cut off before it reached the connection, stays at the
    head, so it goes first on the next drain and nothing overtakes it.  A line
    cut off after it reached the connection may be with the relay: it is
    reported ``maybe_sent`` and never sent again.  Closing the outbox, when its
    talk ends, reports every waiting line ``not_sent``; a line in flight then
    reports what its publish did.  Drains hold :attr:`lock`, shared by every
    outbox of the session, so one line is in flight at a time; an accept holds
    it too, while its publish decides whether the talk happened at all.
    """

    __slots__ = (
        "_closed",
        "_gone",
        "_held",
        "_lock",
        "_queue",
        "_reports",
        "_sending",
    )

    _reports: LineReports
    _queue: deque[Outgoing]
    _lock: asyncio.Lock
    _sending: Outgoing | None  # None: no publish is in flight
    _gone: list[Outgoing]  # sent, or maybe sent, in this talk
    _closed: bool
    _held: bool  # this talk holds the session's send lock

    def __new__(cls, reports: LineReports, lock: asyncio.Lock) -> Self:
        """Create an empty outbox recording in *reports*, draining under *lock*."""
        self = super().__new__(cls)
        self._reports = reports
        self._queue = deque()
        self._lock = lock
        self._sending = None
        self._gone = []
        self._closed = False
        self._held = False
        return self

    @property
    def waiting(self) -> tuple[Outgoing, ...]:
        """The lines not yet sent, in the order they go; the one in flight is not."""
        return tuple(self._queue)

    @property
    def in_flight(self) -> Outgoing | None:  # None: no publish is in flight
        """The line being published now."""
        return self._sending

    def holds(self, line: str) -> bool:
        """Whether this talk has *line*'s text, cut to the body limit, to send.

        A line counts while it waits, while it is in flight, and once it went
        or may have gone.
        """
        cut = line[:MAX_BODY_LEN]
        flying = () if self._sending is None else (self._sending,)
        return any(entry.line == cut for entry in (*self._gone, *flying, *self._queue))

    def add(self, line: str, *, partner: str, key: str) -> Outgoing:
        """Queue *line* for *partner* at *key*; after close it is not sent."""
        entry = Outgoing(line[:MAX_BODY_LEN], partner, key)
        if self._closed:
            self._reports.record(entry, "not_sent")
        else:
            self._queue.append(entry)
        return entry

    def forget_sent(self) -> None:
        """Drop the sent lines' history: no accept will check it again.

        :meth:`holds` consults it only for an accept made while our invite is
        outstanding, so the talk calls this once it connects.
        """
        self._gone.clear()

    def close(self) -> None:
        """End the talk: every waiting line is reported as not sent."""
        self._closed = True
        while self._queue:
            self._reports.record(self._queue.popleft(), "not_sent")

    @asynccontextmanager
    async def holding(self) -> AsyncGenerator[None]:
        """Hold the session's send lock on behalf of this talk.

        The lock is shared by every talk of the session; while this talk holds
        it, :meth:`drain_if_free` on this outbox leaves the sending to the
        holder.  A holder that finishes drains this talk; one cut off leaves its
        lines for the next line or read.
        """
        async with self._lock:
            self._held = True
            try:
                yield
            finally:
                self._held = False

    async def drain(self, publish: LinePublish, ready: Ready = lambda: True) -> None:
        """Send the waiting lines in order, after any drain already running.

        *ready* is asked with the lock held, before each line: the talk can
        change while the drain waits for the lock (a failed accept returns the
        session to its invite), and a line goes only while it may.
        """
        async with self.holding():
            await self._send_all(publish, ready)

    async def drain_if_free(
        self, publish: LinePublish, ready: Ready = lambda: True
    ) -> None:
        """Send the waiting lines unless this talk's drain or accept holds the lock.

        That holder sends this talk's lines itself when it finishes, so waiting
        for it would only delay the caller; a holder cut off leaves them for
        the next line or read.  An ended talk's line in flight is followed by
        no drain of this one, so the caller waits for it instead.
        """
        if not self._held:
            await self.drain(publish, ready)

    async def _send_all(self, publish: LinePublish, ready: Ready) -> None:
        while self._queue and not self._closed and ready():
            entry = self._queue.popleft()
            self._sending = entry
            handoff = Handoff()
            try:
                await publish(entry, handoff)
            except RELAY_ERRORS as exc:
                logger.info("talk line not sent: %s", TalkFrame.failure(exc))
                self._refused(entry)
                return
            except BaseException as exc:  # cut off, or a bug
                self._cut_off(entry, handoff, exc)
                raise
            self._settle(entry, "sent")

    def _cut_off(self, entry: Outgoing, handoff: Handoff, exc: BaseException) -> None:
        """Settle a line whose publish stopped short, by whether it left."""
        logger.info("talk line cut off: %s", TalkFrame.failure(exc))
        if handoff.marked:
            self._settle(entry, "maybe_sent")
        else:
            self._refused(entry)

    def _refused(self, entry: Outgoing) -> None:
        """Put an unsent line back at the head, or report it if the talk ended."""
        self._sending = None
        if self._closed:
            self._reports.record(entry, "not_sent")
        else:
            self._queue.appendleft(entry)

    def _settle(self, entry: Outgoing, outcome: LineOutcome) -> None:
        self._sending = None
        self._gone.append(entry)
        self._reports.record(entry, outcome)
