"""The one-shot timer the channel emitter defers its sends with."""

from __future__ import annotations

import asyncio

from biff.mcp.channel_timer import OneShotTimer


class _Work:
    def __init__(self, *, raises: bool = False) -> None:
        self.runs = 0
        self.failures: list[Exception] = []
        self._raises = raises
        self.timer = OneShotTimer(self.run, self.failures.append)

    async def run(self) -> None:
        self.runs += 1
        if self._raises:
            msg = "work failed"
            raise ValueError(msg)


async def test_an_armed_timer_runs_its_work_once_and_is_then_disarmed() -> None:
    work = _Work()

    work.timer.arm(0.0)
    assert work.timer.armed
    await asyncio.sleep(0.01)

    assert work.runs == 1
    assert not work.timer.armed


async def test_arming_again_replaces_the_earlier_arming() -> None:
    work = _Work()

    work.timer.arm(10.0)
    work.timer.arm(0.0)
    await asyncio.sleep(0.01)

    assert work.runs == 1


async def test_a_cancelled_timer_never_runs() -> None:
    work = _Work()

    work.timer.arm(0.0)
    work.timer.cancel()
    await asyncio.sleep(0.01)

    assert work.runs == 0
    assert not work.timer.armed


async def test_what_the_work_raises_goes_to_the_error_handler() -> None:
    work = _Work(raises=True)

    work.timer.arm(0.0)
    await asyncio.sleep(0.01)

    assert [str(exc) for exc in work.failures] == ["work failed"]


async def test_stop_ends_a_firing_in_progress() -> None:
    started = asyncio.Event()
    finished: list[str] = []

    async def slow() -> None:
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            finished.append("cancelled")
            raise

    timer = OneShotTimer(slow, lambda exc: finished.append(repr(exc)))
    timer.arm(0.0)
    await started.wait()

    await timer.stop()

    assert finished == ["cancelled"]
    assert not timer.armed
