"""Independent requests run together; every one finishes before an error shows."""

from __future__ import annotations

import asyncio

import pytest

from biff.daemon.together import Together


async def test_work_runs_together_not_one_after_another() -> None:
    running = peak = 0

    async def request() -> None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02)
        running -= 1

    await Together(request(), request(), request()).run()

    assert peak == 3


async def test_every_request_finishes_before_the_first_error_is_raised() -> None:
    finished: list[str] = []

    async def slow() -> None:
        await asyncio.sleep(0.05)
        finished.append("slow")

    async def failing() -> None:
        msg = "refused"
        raise ValueError(msg)

    with pytest.raises(ValueError, match="refused"):
        await Together(failing(), slow()).run()

    assert finished == ["slow"]


async def test_the_first_error_in_argument_order_is_the_one_raised() -> None:
    async def fail_late() -> None:
        await asyncio.sleep(0.02)
        msg = "first"
        raise ValueError(msg)

    async def fail_early() -> None:
        msg = "second"
        raise KeyError(msg)

    with pytest.raises(ValueError, match="first"):
        await Together(fail_late(), fail_early()).run()
