"""A background task that keeps an event pump reading for a connection's life."""

from __future__ import annotations

import asyncio
from contextlib import suppress
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from biff.cli_events import EventPump

__all__ = ["PumpTask"]


@final
class PumpTask:
    """Runs an :class:`EventPump` as a background task for a connection's life."""

    __slots__ = ("_events", "_task")

    _events: EventPump
    _task: asyncio.Task[None]

    def __new__(cls, events: EventPump) -> Self:
        """Start reading *events* in the background."""
        self = super().__new__(cls)
        self._events = events
        self._task = asyncio.create_task(events.read())
        return self

    @property
    def events(self) -> EventPump:
        """The pump this task feeds."""
        return self._events

    async def stop(self) -> None:
        """Stop reading."""
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
