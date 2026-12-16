"""What a NATS relay provisions on a new connection, and what it does without."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from nats.js.errors import BadRequestError

from biff.daemon.stores.nats_provision import _INBOX_DUPLICATE_WINDOW_SECONDS
from biff.nats_relay import NatsRelay


def _relay() -> NatsRelay:
    return NatsRelay(url="tls://fake:4222", repo_name="test", stream_prefix="t")


def _js(add_stream: AsyncMock) -> MagicMock:
    js = MagicMock()
    js.add_stream = add_stream
    return js


async def test_the_wtmp_stream_is_available_once_it_is_created() -> None:
    relay = _relay()
    await relay._provision_wtmp(_js(AsyncMock()))
    assert relay._wtmp_available is True


async def test_a_wtmp_stream_that_differs_from_the_existing_one_is_used_as_it_is() -> (
    None
):
    relay = _relay()
    await relay._provision_wtmp(_js(AsyncMock(side_effect=BadRequestError())))
    assert relay._wtmp_available is True


async def test_a_full_account_leaves_history_off_and_messaging_on() -> None:
    relay = _relay()
    full = BadRequestError()
    full.description = "maximum number of streams reached"
    relay._wtmp_available = True
    await relay._provision_wtmp(_js(AsyncMock(side_effect=full)))
    assert relay._wtmp_available is False


async def test_any_other_wtmp_failure_leaves_history_off() -> None:
    relay = _relay()
    relay._wtmp_available = True
    await relay._provision_wtmp(_js(AsyncMock(side_effect=OSError("down"))))
    assert relay._wtmp_available is False


async def test_the_inbox_stream_is_created_with_the_work_queue_filter() -> None:
    relay = _relay()
    kv = MagicMock()
    js = MagicMock()
    js.create_key_value = AsyncMock(return_value=kv)
    js.add_stream = AsyncMock()
    nc = MagicMock()
    nc.jetstream = MagicMock(return_value=js)
    await relay._provision(nc)
    configs = [call.kwargs["config"] for call in js.add_stream.await_args_list]
    inbox = next(c for c in configs if c.name == "t-inbox")
    assert inbox.subjects == ["t.*.inbox.>"]


def test_a_spilled_message_is_deduplicated_for_longer_than_a_retry_interval() -> None:
    assert _INBOX_DUPLICATE_WINDOW_SECONDS > 120


@pytest.mark.parametrize("prefix", ["", "a.b", "a b", "a*"])
def test_a_stream_prefix_that_would_break_subject_routing_is_refused(
    prefix: str,
) -> None:
    with pytest.raises(ValueError, match="stream_prefix"):
        NatsRelay(stream_prefix=prefix)
