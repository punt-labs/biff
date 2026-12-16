"""The reconcile loop checks on a tick, survives a failing check and releases."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from biff.daemon.operations.reconcile_loop import ReconcileLoop

if TYPE_CHECKING:
    import pytest


class _Calls:
    def __init__(self, *, failing: bool = False) -> None:
        self.checks = 0
        self.released = 0
        self._failing = failing
        self.ticked = asyncio.Event()

    async def check(self) -> None:
        self.checks += 1
        self.ticked.set()
        if self._failing:
            raise RuntimeError("boom")

    async def release(self) -> None:
        self.released += 1


async def test_it_checks_repeatedly_and_releases_when_stopped() -> None:
    calls = _Calls()
    loop = ReconcileLoop("t", 0.01, calls.check, calls.release)
    before = loop.running
    loop.start()
    during = loop.running
    await asyncio.wait_for(calls.ticked.wait(), 2)
    await asyncio.sleep(0.05)
    loop.stop()
    await asyncio.sleep(0.05)
    assert calls.checks >= 2
    assert calls.released == 1
    assert (before, during, loop.running) == (False, True, False)


async def test_a_failing_check_is_logged_and_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = _Calls(failing=True)
    loop = ReconcileLoop("t", 0.01, calls.check, calls.release)
    with caplog.at_level(logging.ERROR):
        loop.start()
        await asyncio.sleep(0.1)
        loop.stop()
        await asyncio.sleep(0.02)
    assert calls.checks >= 2
    assert "t check failed" in caplog.text


async def test_starting_twice_runs_one_loop() -> None:
    calls = _Calls()
    loop = ReconcileLoop("t", 10, calls.check, calls.release)
    loop.start()
    loop.start()
    await asyncio.sleep(0.05)
    loop.stop()
    await asyncio.sleep(0.02)
    assert calls.checks == 1
    assert calls.released == 1


async def test_a_loop_with_nothing_to_release_stops_cleanly() -> None:
    calls = _Calls()
    loop = ReconcileLoop("t", 0.01, calls.check)
    loop.start()
    await asyncio.wait_for(calls.ticked.wait(), 2)
    loop.stop()
    await asyncio.sleep(0.02)
    assert (loop.running, calls.released) == (False, 0)


async def test_halt_waits_for_the_release_to_finish() -> None:
    released: list[str] = []

    async def check() -> None:
        return None

    async def release() -> None:
        await asyncio.sleep(0)
        released.append("done")

    loop = ReconcileLoop("t", 3600, check, release)
    loop.start()
    await asyncio.sleep(0)
    await loop.halt()
    assert released == ["done"]
    assert not loop.running
