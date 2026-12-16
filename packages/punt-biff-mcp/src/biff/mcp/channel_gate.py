"""When an event may go out: connected, initialised and mesg on (DES-087)."""

from __future__ import annotations

from enum import Enum, auto
from typing import Protocol


class Gate(Enum):
    """Whether an event may go out now."""

    OPEN = auto()
    CLOSED = auto()  # not initialised, or mesg off: stays owed, nothing to retry
    UNREADABLE = auto()  # the mesg record could not be read: try again


class ReadinessGate(Protocol):
    """What the emitter asks before it sends: ready and allowed, or not."""

    def initializing(self) -> None:
        """Close the gate: the client sent ``initialize`` and is not yet ready."""
        ...

    def initialized(self) -> None:
        """Open the gate to the client: it sent ``notifications/initialized``."""
        ...

    async def state(self) -> Gate:
        """Say whether an event may go out now."""
        ...
