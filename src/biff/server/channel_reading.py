"""What the channel emitter reads, and the one reading of a kind."""

from __future__ import annotations

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from biff.server.channel_content import ChannelEvent, EventKind

if TYPE_CHECKING:
    from collections.abc import Mapping


class EventSink(Protocol):
    """Where an event goes: one connection to a client that takes events.

    The emitter's detection, content, rate limit and last-sent record know
    nothing of the transport; ``ChannelLink`` is the Claude Code one.
    """

    @property
    def is_open(self) -> bool:
        """Whether the connection can still carry an event."""
        ...

    async def send(self, content: str, meta: Mapping[str, str]) -> None:
        """Hand one event to the connection; raise if it cannot take it."""
        ...


class ArrivalReader(Protocol):
    """What the emitter reads kinds from: one reading of a kind at a time."""

    async def reading(self, kind: EventKind) -> Reading:
        """Read *kind* now: its fingerprint, whether it is newer, and its event."""
        ...


@dataclass(frozen=True, slots=True)
class Reading:
    """What one kind looks like right now, taken before any send.

    *fingerprint* changes when something of that kind arrives.  *commit*
    advances the last-sent record to the value this reading took, which is the
    value read before the send, so an arrival during the send survives it.
    """

    kind: EventKind
    fingerprint: Hashable
    is_newer: bool
    event: ChannelEvent | None
    commit: Callable[[], None]

    @property
    def is_owed(self) -> bool:
        """Whether an event is owed: newer than the record, and still true."""
        return self.is_newer and self.event is not None
