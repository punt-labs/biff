"""``Courier`` retries transport failures once and reports what it confirmed."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, cast
from uuid import UUID

import pytest
from nats.errors import TimeoutError as NatsTimeoutError

from biff.daemon.operations._messaging import Courier

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay
    from biff.wire.models import Message


class _ScriptedRelay:
    """A relay whose ``deliver`` raises the next scripted error, then succeeds."""

    def __init__(self, *errors: BaseException) -> None:
        self._errors = list(errors)
        self.ids: list[UUID] = []

    async def deliver(
        self, message: Message, *, sender_key: str = "", target_repo: str | None = None
    ) -> None:
        del sender_key, target_repo
        self.ids.append(message.id)
        if self._errors:
            raise self._errors.pop(0)


def _courier(relay: _ScriptedRelay) -> Courier:
    return Courier(
        cast("Relay", relay), from_user="kai", from_tty="tty1", session_key="k"
    )


async def _deliver(relay: _ScriptedRelay, chunks: list[str]):
    return await _courier(relay).deliver(
        to_user="eric", target_repo=None, chunks=chunks, display="eric"
    )


class TestCourierRetry:
    async def test_one_transport_failure_is_retried_and_logged(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = _ScriptedRelay(TimeoutError("nats: timeout"))
        with caplog.at_level(logging.INFO, logger="biff.daemon.operations._messaging"):
            delivery = await _deliver(relay, ["a", "b"])
        assert delivery.ok
        assert relay.ids[0] == relay.ids[1]  # the retry resends the same message
        assert any("retrying" in r.getMessage() for r in caplog.records)

    async def test_second_transport_failure_is_reported_without_its_text(
        self,
    ) -> None:
        relay = _ScriptedRelay(
            NatsTimeoutError(), OSError("secret nats://user:pw@host")
        )
        delivery = await _deliver(relay, ["a"])
        assert not delivery.ok
        assert "failed twice" in delivery.text
        assert "pw@host" not in delivery.text

    async def test_a_non_transport_error_on_the_retry_propagates_with_the_count(
        self,
    ) -> None:
        relay = _ScriptedRelay(TimeoutError(), KeyError("bug"))
        with pytest.raises(KeyError) as raised:
            await _deliver(relay, ["a"])
        assert raised.value.__notes__ == ["0/1 part(s) confirmed sent."]

    async def test_a_validation_error_on_the_first_try_propagates(self) -> None:
        relay = _ScriptedRelay(ValueError("bad repo"))
        with pytest.raises(ValueError, match="bad repo"):
            await _deliver(relay, ["a"])
