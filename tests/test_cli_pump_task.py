"""The pump task reads events until it is stopped."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

from biff.cli.events import EventPump
from biff.cli.pump_task import PumpTask
from biff.wire.frames import Event

if TYPE_CHECKING:
    from biff.client.connection import DaemonClient


class _Replay:
    """A connection that delivers the events it was given, then waits."""

    def __init__(self, events: list[Event]) -> None:
        self._events = events

    async def next_event(self) -> Event:
        if self._events:
            return self._events.pop(0)
        await asyncio.Event().wait()
        raise AssertionError


async def test_the_task_feeds_its_pump_until_stopped() -> None:
    event = Event.model_validate({"seq": 1, "kind": "mail"})
    task = PumpTask(EventPump(cast("DaemonClient", _Replay([event]))))
    task.start()
    await asyncio.wait_for(task.events.wake.wait(), timeout=2.0)
    assert [e.kind for e in task.events.take()] == ["mail"]
    await task.stop()
    assert task.events.lost == ""


async def test_a_task_not_started_reads_nothing_and_stops_cleanly() -> None:
    event = Event.model_validate({"seq": 1, "kind": "mail"})
    task = PumpTask(EventPump(cast("DaemonClient", _Replay([event]))))
    await asyncio.sleep(0.05)
    assert task.events.take() == []
    await task.stop()
