"""A wake poke reports a relay outage and lets a code bug through."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest
from nats.errors import NoServersError

from biff.daemon.stores.nats_connection import NatsSupport
from biff.wire.failure_log import EpisodeLog


async def _poke(support: NatsSupport, nc: AsyncMock) -> None:
    await support.poke(AsyncMock(return_value=nc), lambda: "subject", "wake")


async def test_a_poke_publishes_on_its_subject() -> None:
    nc = AsyncMock()
    await _poke(NatsSupport(), nc)
    nc.publish.assert_awaited_once_with("subject", b"1")


@pytest.mark.parametrize("failure", [NoServersError(), OSError("down"), TimeoutError()])
async def test_an_outage_is_logged_and_dropped(
    failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    nc = AsyncMock()
    nc.publish.side_effect = failure
    with caplog.at_level(logging.WARNING, logger="biff.nats_relay"):
        await _poke(NatsSupport(), nc)
    assert [r.levelno for r in caplog.records] == [logging.WARNING]


async def test_a_code_bug_in_a_poke_is_logged_at_error_and_never_reaches_the_caller(
    caplog: pytest.LogCaptureFixture,
) -> None:
    nc = AsyncMock()
    nc.publish.side_effect = TypeError("bug")
    with caplog.at_level(logging.WARNING, logger="biff.nats_relay"):
        await _poke(NatsSupport(), nc)
    assert [r.levelno for r in caplog.records] == [logging.ERROR]


async def test_a_fault_while_recording_the_recovery_never_reaches_the_caller(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _boom(_log: EpisodeLog, _what: str) -> None:
        raise RuntimeError("log fault")

    monkeypatch.setattr(EpisodeLog, "recovered", _boom)
    with caplog.at_level(logging.WARNING, logger="biff.nats_relay"):
        await _poke(NatsSupport(), AsyncMock())
    assert [r.levelno for r in caplog.records] == [logging.ERROR]
