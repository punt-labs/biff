"""Mail a read served is confirmed late: on the timer or on the next request."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast

from biff.client.errors import ConnectionLostError
from biff.server.mcp_link import MailSettlement

if TYPE_CHECKING:
    import pytest

    from biff.client.held_reply import HeldReply


class _Held:
    def __init__(self, failure: Exception | None = None) -> None:
        self.confirmed = 0
        self._failure = failure

    async def confirm(self) -> None:
        self.confirmed += 1
        if self._failure is not None:
            raise self._failure


def _held(failure: Exception | None = None) -> tuple[_Held, HeldReply]:
    held = _Held(failure)
    return held, cast("HeldReply", held)


class _Then:
    def __init__(self) -> None:
        self.ran = 0

    async def __call__(self) -> None:
        self.ran += 1


async def test_the_next_request_confirms_the_mail_then_runs_what_follows() -> None:
    settlement = MailSettlement(60.0)
    fake, held = _held()
    then = _Then()
    settlement.hold("s", held, then)
    await settlement.settle("s")
    assert (fake.confirmed, then.ran) == (1, 1)
    await settlement.settle("s")
    assert (fake.confirmed, then.ran) == (1, 1)
    await settlement.close(settle_reads=False)


async def test_the_timer_confirms_the_mail_when_no_request_comes() -> None:
    settlement = MailSettlement(0.01)
    fake, held = _held()
    then = _Then()
    settlement.hold("s", held, then)
    await asyncio.sleep(0.1)
    assert (fake.confirmed, then.ran) == (1, 1)
    await settlement.close(settle_reads=False)


async def test_closing_without_settling_leaves_the_mail_unconfirmed() -> None:
    settlement = MailSettlement(60.0)
    fake, held = _held()
    settlement.hold("s", held, _Then())
    await settlement.close(settle_reads=False)
    await asyncio.sleep(0.02)
    assert fake.confirmed == 0


async def test_closing_with_settle_reads_waits_for_the_timers() -> None:
    settlement = MailSettlement(0.01)
    fake, held = _held()
    settlement.hold("s", held, _Then())
    await settlement.close(settle_reads=True)
    assert fake.confirmed == 1


async def test_a_confirmation_that_fails_is_logged_and_skips_what_follows(
    caplog: pytest.LogCaptureFixture,
) -> None:
    settlement = MailSettlement(60.0)
    fake, held = _held(ConnectionLostError("gone"))
    then = _Then()
    settlement.hold("s", held, then)
    with caplog.at_level(logging.WARNING):
        await settlement.settle("s")
    assert fake.confirmed == 1
    assert then.ran == 0
    assert "mail read is not confirmed to biffd yet" in caplog.text
    await settlement.close(settle_reads=False)
