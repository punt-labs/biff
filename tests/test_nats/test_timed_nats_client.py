"""Every request biff sends to the relay is timed, so a slow one can be named."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast

from nats.aio.client import Client as NatsClient

from biff import nats_connection
from biff.nats_connection import NatsSupport

if TYPE_CHECKING:
    import pytest
    from nats.aio.msg import Msg

_REPLY = cast("Msg", object())


async def _answer(
    self: NatsClient,
    subject: str,
    payload: bytes = b"",
    timeout: float = 0.5,
    old_style: bool = False,
    headers: dict[str, str] | None = None,
) -> Msg:
    return _REPLY


async def test_a_slow_request_is_logged_with_its_subject_and_duration(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(NatsClient, "request", _answer)
    monkeypatch.setattr(nats_connection, "_SLOW_REQUEST_SECONDS", 0.0)

    with caplog.at_level(logging.INFO, logger="biff.nats_connection"):
        reply = await NatsSupport.client().request("$JS.API.STREAM.INFO.x.y.z")

    assert reply is _REPLY
    messages = [r.getMessage() for r in caplog.records]
    assert any(
        m.startswith("relay request $JS.API.STREAM.INFO took ") for m in messages
    )


async def test_a_fast_request_is_not_logged_at_info(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(NatsClient, "request", _answer)
    monkeypatch.setattr(nats_connection, "_SLOW_REQUEST_SECONDS", 3600.0)

    with caplog.at_level(logging.INFO, logger="biff.nats_connection"):
        await NatsSupport.client().request("$JS.API.STREAM.INFO.x")

    assert not caplog.records
