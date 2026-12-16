"""A doctor's channel-check request reaches the hop, or is refused with a reason."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.daemon.domain.channel_check_messages import CheckRequest
from biff.daemon.operations.check_requests import CheckRequests

if TYPE_CHECKING:
    import pytest

_REPLY = "_INBOX.abc"


@dataclass(frozen=True)
class _Msg:
    data: bytes


class _Refusals:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def publish(self, reply: str, reason: str) -> None:
        self.sent.append((reply, reason))


async def test_a_request_becomes_a_token_for_listeners() -> None:
    requests = CheckRequests("s", None)
    with requests.hop.listen() as tokens:
        await requests.on_check(_Msg(CheckRequest(_REPLY).to_payload()))
        assert not tokens.empty()


async def test_a_malformed_request_is_dropped() -> None:
    refusals = _Refusals()
    requests = CheckRequests("s", refusals.publish)
    with requests.hop.listen() as tokens:
        await requests.on_check(_Msg(b"nonsense"))
        assert tokens.empty()
    assert refusals.sent == []


async def test_a_reply_that_is_not_an_inbox_is_refused_without_a_reply() -> None:
    refusals = _Refusals()
    requests = CheckRequests("s", refusals.publish)
    await requests.on_check(_Msg(CheckRequest("some.other.subject").to_payload()))
    assert refusals.sent == []


async def test_a_rate_limited_request_is_refused_with_the_reason() -> None:
    refusals = _Refusals()
    requests = CheckRequests("s", refusals.publish)
    payload = CheckRequest(_REPLY).to_payload()
    await requests.on_check(_Msg(payload))
    await requests.on_check(_Msg(payload))
    assert [reply for reply, _ in refusals.sent] == [_REPLY]
    assert "rate-limited" in refusals.sent[0][1]


async def test_a_rate_limited_request_with_no_way_to_refuse_is_only_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    requests = CheckRequests("s", None)
    payload = CheckRequest(_REPLY).to_payload()
    await requests.on_check(_Msg(payload))
    with caplog.at_level(logging.WARNING):
        await requests.on_check(_Msg(payload))
    assert "channel check refused for s" in caplog.text


async def test_a_refusal_the_relay_cannot_carry_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def broken(reply: str, reason: str) -> None:
        del reply, reason
        raise ConnectionError

    requests = CheckRequests("s", broken)
    payload = CheckRequest(_REPLY).to_payload()
    await requests.on_check(_Msg(payload))
    with caplog.at_level(logging.WARNING):
        await requests.on_check(_Msg(payload))
    assert "channel check refusal not sent" in caplog.text
