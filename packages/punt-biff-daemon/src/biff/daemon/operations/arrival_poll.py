"""The pass that finds what arrived for a session, on a push or on the clock."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.refusal import ClientGoneError
from biff.daemon.domain.relay_errors import RELAY_ERRORS, RelayLog
from biff.daemon.operations.arrivals_reading import ArrivalsReading

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from pydantic import JsonValue

    from biff.daemon.operations.sessions import Session
    from biff.wire.frames import EventKind
    from biff.wire.models import WallPost

__all__ = ["ArrivalPoll"]

logger = logging.getLogger(__name__)

_WHAT = "subscription check"


@dataclass(frozen=True, slots=True)
class _Reading:
    """What one read of the relay found."""

    mark: int
    wall: WallPost | None
    count: int  # the unread count; read while the mark rose or mail is unread
    rose: bool = False  # the mark rose since the last reading


@final
class ArrivalPoll:
    """Reads a session's mail mark and wall and announces what rose.

    There is one pass, run when a push of an arrival notice wakes it and every
    *interval* seconds whether or not one came (``PushWake`` and ``PollWake`` of
    ``notification-mail-event.tex``): a push is at least once and may be lost, a
    wake is a flag so a repeat changes nothing, and the pass reads every kind, so
    no kind waits on another.  It marks no mail read.

    A client that has left ends the poll quietly: nothing is announced to a
    connection that is gone, and an arrival whose notice was not delivered is not
    counted as announced.

    A relay outage is not fatal: the pass is tried again, the client is told once
    that it is ``degraded`` and once that it ``recovered``, and one log line is
    written per episode rather than one per pass.
    """

    __slots__ = (
        "_degraded",
        "_emit",
        "_interval",
        "_log",
        "_reading",
        "_session",
        "_summarized",
        "_wake",
    )

    _session: Session
    _emit: Callable[[EventKind, JsonValue], Awaitable[None]]
    _interval: float
    _wake: asyncio.Event
    _reading: ArrivalsReading
    _log: RelayLog
    _degraded: bool
    _summarized: asyncio.Event

    def __new__(
        cls,
        session: Session,
        emit: Callable[[EventKind, JsonValue], Awaitable[None]],
        interval: float,
        wake: asyncio.Event,
    ) -> Self:
        """Poll *session* every *interval* seconds, or when *wake* is set."""
        self = super().__new__(cls)
        self._session = session
        self._emit = emit
        self._interval = interval
        self._wake = wake
        self._reading = ArrivalsReading(session)
        self._log = RelayLog(logger)
        self._degraded = False
        self._summarized = asyncio.Event()
        return self

    @property
    def summarized(self) -> asyncio.Event:
        """Set once the starting summary, and the wall if any, has been sent."""
        return self._summarized

    async def run(self) -> None:
        """Send the current summary, then each arrival, until the client leaves."""
        try:
            seen = await self._baseline()
            await self._emit("unread", {"count": seen.count})
            if seen.wall is not None:
                await self._emit("wall", seen.wall.model_dump(mode="json"))
            self._summarized.set()
            while True:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), self._interval)
                self._wake.clear()
                try:
                    reading = await self._read(seen)
                except RELAY_ERRORS as exc:
                    await self._outage(exc)
                    continue
                await self._recovered()
                await self._announce(reading, seen)
                seen = reading
        except ClientGoneError:
            logger.debug("client left; the arrival poll ends")

    async def _baseline(self) -> _Reading:
        """Read the starting point, retrying through an outage."""
        relay = self._session.context.relay
        while True:
            try:
                mark = await self._reading.mark()
                wall = await relay.get_wall()
                count = await self._reading.unread()
            except RELAY_ERRORS as exc:
                await self._outage(exc)
                await asyncio.sleep(self._interval)
            else:
                await self._recovered()
                return _Reading(mark, wall, count)

    async def _read(self, seen: _Reading) -> _Reading:
        """Read the relay: the mark, the wall, and the count while it can change.

        A read can lower the mark, so only a rise is an arrival; the count can fall
        with the mark where it was (mail read elsewhere), so it is read while any
        mail is unread, and not otherwise, which spares the relay a read per pass.
        """
        current = await self._reading.mark()
        posted = await self._session.context.relay.get_wall()
        rose = current > seen.mark
        count = await self._reading.unread() if rose or seen.count else seen.count
        return _Reading(current, posted, count, rose)

    async def _announce(self, reading: _Reading, seen: _Reading) -> None:
        """Emit what *reading* finds new, against what *seen* last.

        A send that fails ends the poll with the error, so an arrival whose
        notice was not delivered is never counted as announced.  A send is the
        client's business, not the relay's: it is never reported as an outage.
        A fall of the count, or a wall that went, is no arrival: it is said as an
        ``unread`` event, which a client answers by reading the session again and
        which no notice or voice follows.
        """
        if reading.rose:
            await self._emit("mail", {"count": reading.count, "mark": reading.mark})
        elif reading.count < seen.count or (reading.wall is None and seen.wall):
            await self._emit("unread", {"count": reading.count})
        if reading.wall is not None and reading.wall != seen.wall:
            await self._emit("wall", reading.wall.model_dump(mode="json"))

    async def _outage(self, exc: Exception) -> None:
        self._log.failed(_WHAT, exc)
        if not self._degraded:
            self._degraded = True
            await self._emit("degraded", {"reason": type(exc).__name__})

    async def _recovered(self) -> None:
        self._log.recovered(_WHAT)
        if self._degraded:
            self._degraded = False
            await self._emit("recovered", {})
