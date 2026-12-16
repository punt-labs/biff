"""A wake poke that cannot be sent is dropped, and the debug log says why."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock

import pytest

from biff.nats_relay import NatsRelay
from biff.wire.models import RelayConnectError


def _failing_relay(monkeypatch: pytest.MonkeyPatch) -> NatsRelay:
    relay = NatsRelay(url="nats://localhost:4222", repo_name="r")
    monkeypatch.setattr(
        relay._link,
        "live_nc_or_reconnect",
        AsyncMock(side_effect=RelayConnectError("Relay connection failed: host")),
    )
    return relay


def _cause_is_logged(caplog: pytest.LogCaptureFixture, text: str) -> bool:
    return any(
        text in r.message and r.exc_info is not None
        for r in caplog.records
        if r.levelno == logging.DEBUG
    )


class TestNotificationFailureIsLogged:
    @pytest.mark.anyio()
    async def test_a_wall_poke_that_fails_is_dropped_with_its_cause(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = _failing_relay(monkeypatch)
        with caplog.at_level(logging.DEBUG):
            await relay._publish_wall_notification("r")
        assert _cause_is_logged(caplog, "Wall notification failed")

    @pytest.mark.anyio()
    async def test_a_talk_poke_that_fails_is_dropped_with_its_cause(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = _failing_relay(monkeypatch)
        with caplog.at_level(logging.DEBUG):
            await relay._publish_talk_notification("eric:abc12345", None, "kai:t1")
        assert _cause_is_logged(caplog, "Talk notification failed")
