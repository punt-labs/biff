"""A connection holds one subscription and reacts when its run is over."""

from __future__ import annotations

import asyncio

from biff.daemon.operations.connection_hold import ConnectionHold


async def _forever() -> None:
    await asyncio.Event().wait()


async def test_a_second_subscription_is_refused() -> None:
    hold = ConnectionHold()
    first = asyncio.create_task(_forever())
    second = asyncio.create_task(_forever())
    assert hold.hold_subscription(first)
    assert not hold.hold_subscription(second)
    hold.release_subscription()
    second.cancel()
    await asyncio.sleep(0)
    assert first.cancelled()


async def test_release_without_a_subscription_does_nothing() -> None:
    ConnectionHold().release_subscription()


async def test_replace_cancels_the_subscription_and_runs_the_reaction() -> None:
    hold = ConnectionHold()
    task = asyncio.create_task(_forever())
    heard: list[str] = []
    hold.hold_subscription(task)
    hold.on_replaced(lambda: heard.append("replaced"))
    hold.on_ended(lambda: heard.append("ended"))
    hold.replace()
    await asyncio.sleep(0)
    assert heard == ["replaced"]
    assert task.cancelled()


async def test_end_cancels_the_subscription_and_runs_the_other_reaction() -> None:
    hold = ConnectionHold()
    task = asyncio.create_task(_forever())
    heard: list[str] = []
    hold.hold_subscription(task)
    hold.on_replaced(lambda: heard.append("replaced"))
    hold.on_ended(lambda: heard.append("ended"))
    hold.end()
    await asyncio.sleep(0)
    assert heard == ["ended"]
    assert task.cancelled()


async def test_with_no_reactions_registered_replace_and_end_are_silent() -> None:
    hold = ConnectionHold()
    hold.replace()
    hold.end()
