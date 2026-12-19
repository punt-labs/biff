"""One numbered, content-free notice outstanding per hosted MCP session run."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Hashable
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Protocol, runtime_checkable

from biff.mcp.channel_content import EventKind
from biff.mcp.channel_rate import RateLimit, RateWindow

if TYPE_CHECKING:
    from collections.abc import Generator

    from biff.mcp.arrivals_snapshot import ArrivalsSnapshot
    from biff.mcp.channel_reading import EventSink, Reading


@runtime_checkable
class ReceiptSource(Protocol):
    """Hosted tool and channel connections share this run's receipts."""

    @property
    def receipts(self) -> ChannelReceipts:
        """Return the session run's pending notice state."""
        ...


_READ = {
    EventKind.MAIL: "read",
    EventKind.WALL: "wall",
    EventKind.TALK_INVITE: "talk_read",
    EventKind.TALK_MESSAGE: "talk_read",
}

_SUMMARY = {
    EventKind.MAIL: "Call read_messages: new biff mail.",
    EventKind.WALL: "Call wall: new wall.",
    EventKind.TALK_INVITE: "Call talk_read: talk invite.",
    EventKind.TALK_MESSAGE: "Call talk_read: new talk message.",
}


@dataclass(slots=True)
class ChannelReceipts:
    """Hold only the outstanding number, kind and revision across proxy loss.

    Re-read arrivals after confirmation to discover changes behind the notice.
    Walls and invitations can remain visible even after a successful read.
    """

    limit: ClassVar[RateLimit] = RateLimit()
    _rate: RateWindow = field(
        default_factory=lambda: RateWindow(ChannelReceipts.limit, time.monotonic)
    )
    _number: int = 0
    _pending: EventKind | None = None
    _revision: Hashable = None
    _seen: dict[EventKind, Hashable] = field(default_factory=dict[EventKind, Hashable])
    _listeners: set[Callable[[], None]] = field(default_factory=set[Callable[[], None]])

    @contextmanager
    def listening(self, wake: Callable[[], None]) -> Generator[None]:
        """Wake the proxy's feed after a read on a separate HTTP request."""
        self._listeners.add(wake)
        try:
            yield
        finally:
            self._listeners.discard(wake)

    @property
    def pending(self) -> EventKind | None:
        """The only kind eligible for resend while waiting for its read."""
        return self._pending

    @property
    def wait(self) -> float:
        """Time until the next attempt, including on a new transport."""
        return 0 if self._pending is None else self._rate.opens_in(self._pending)

    def match(self, method: str) -> int | None:
        """Capture the number before dispatch so a delayed reply cannot skip one."""
        if self._pending is not None and _READ[self._pending] == method:
            return self._number
        return None

    def confirm(self, number: int) -> bool:
        """Settle only a matching, successfully delivered read."""
        kind = self._pending
        if kind is None or number != self._number:
            return False
        if kind in (EventKind.WALL, EventKind.TALK_INVITE):
            self._seen[kind] = self._revision
        self._pending = None
        self._revision = None
        self.wake()
        return True

    def wake(self) -> None:
        """Refresh the channel after a read or a change to mesg."""
        for wake in self._listeners:
            wake()

    def attempt(self, kind: EventKind, revision: Hashable) -> int:
        """Charge before enqueue: even a failed send can have reached the proxy."""
        if self._pending not in (None, kind) or self._rate.opens_in(kind) > 0:
            msg = "notice blocked by a pending receipt or rate limit"
            raise RuntimeError(msg)
        if self._pending is None:
            self._number += 1
            self._pending = kind
            self._revision = revision
        self._rate.record(kind)
        return self._number

    async def deliver(
        self, reading: Reading, snapshot: ArrivalsSnapshot, sink: EventSink
    ) -> float | None:
        """Send or hold one notice; return the delay to the next fresh pass."""
        kind = reading.kind
        revision = reading.fingerprint
        if kind is EventKind.TALK_INVITE:
            revision = frozenset(snapshot.invites)
        if self._pending is None:
            if reading.event is None:
                self._seen.pop(kind, None)
                return None
            if not reading.is_owed or self._seen.get(kind) == revision:
                return None
        elif kind != self._pending:
            return None
        if (delay := self._rate.opens_in(kind)) > 0:
            return delay
        number = self.attempt(kind, revision)
        await sink.send(_SUMMARY[kind], {"kind": kind.value, "seq": str(number)})
        logging.getLogger(__name__).info(
            "channel event (%s) queued, seq=%d", kind, number
        )
        return self.wait
