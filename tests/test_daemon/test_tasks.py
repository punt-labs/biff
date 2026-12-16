"""Tests for background tasks that must not die silently."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from biff.daemon.domain.tasks import spawn_supervised

if TYPE_CHECKING:
    import pytest


async def test_a_task_that_raises_is_logged_and_reported(
    caplog: pytest.LogCaptureFixture,
) -> None:
    deaths: list[BaseException] = []

    async def boom() -> None:
        msg = "kaput"
        raise RuntimeError(msg)

    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.tasks"):
        task = spawn_supervised(boom(), "demo", deaths.append)
        await asyncio.wait([task])
        await asyncio.sleep(0)
    assert [str(exc) for exc in deaths] == ["kaput"]
    assert "demo task died" in caplog.text


async def test_a_cancelled_task_is_a_normal_end(
    caplog: pytest.LogCaptureFixture,
) -> None:
    deaths: list[BaseException] = []

    async def forever() -> None:
        await asyncio.Event().wait()

    with caplog.at_level(logging.ERROR, logger="biff.daemon.domain.tasks"):
        task = spawn_supervised(forever(), "demo", deaths.append)
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.wait([task])
        await asyncio.sleep(0)
    assert deaths == []
    assert caplog.text == ""


async def test_a_task_that_finishes_cleanly_reports_nothing() -> None:
    deaths: list[BaseException] = []
    ran: list[str] = []

    async def fine() -> None:
        ran.append("ok")

    task = spawn_supervised(fine(), "demo", deaths.append)
    await asyncio.wait([task])
    await asyncio.sleep(0)
    assert ran == ["ok"]
    assert deaths == []
