"""A background task that keeps an event pump reading for a connection's life."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from biff.cli.events import EventPump

__all__ = ["PumpTask"]


@final
class PumpTask:
    """Runs an :class:`EventPump` as a background task for a connection's life."""

    __slots__ = ("_events", "_tasks")

    _events: EventPump
    _tasks: tuple[asyncio.Task[None], ...]  # empty until started: inert to construct

    def __new__(cls, events: EventPump) -> Self:
        """Create a pump task that is not reading yet."""
        self = super().__new__(cls)
        self._events = events
        self._tasks = ()
        return self

    def start(self) -> None:
        """Begin reading in the background."""
        self._tasks = (asyncio.create_task(self._events.read()),)

    @property
    def events(self) -> EventPump:
        """The pump this task feeds."""
        return self._events

    async def stop(self) -> None:
        """Stop reading; a task never started has nothing to stop."""
        tasks, self._tasks = self._tasks, ()
        await asyncio.gather(*map(PumpTask._cancelled, tasks), return_exceptions=True)

    @staticmethod
    def _cancelled(task: asyncio.Task[None]) -> asyncio.Task[None]:
        """Cancel *task* and return it, so the caller can wait for it to end."""
        task.cancel()
        return task
