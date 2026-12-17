"""Delivery of a message over NATS and the pokes that follow it."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

from biff.nats_relay import NatsRelay
from biff.wire.models import Message

if TYPE_CHECKING:
    from collections.abc import Awaitable

    import pytest


def _wired(monkeypatch: pytest.MonkeyPatch) -> tuple[NatsRelay, MagicMock, MagicMock]:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test", stream_prefix="t")
    js = MagicMock()
    js.publish = AsyncMock()
    nc = MagicMock()
    nc.publish = AsyncMock()

    async def tracked(_what: str, awaitable: Awaitable[object]) -> object:
        return await awaitable

    monkeypatch.setattr(
        relay._link, "ensure_connected", AsyncMock(return_value=(js, None))
    )
    monkeypatch.setattr(relay._link, "live_nc_or_reconnect", AsyncMock(return_value=nc))
    monkeypatch.setattr(relay._link, "tracked", tracked)
    return relay, js, nc


async def test_a_targeted_message_is_published_to_the_tty_subject(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, _ = _wired(monkeypatch)
    message = Message(from_user="kai", to_user="eric:ab12", body="hi")
    await relay.deliver(message)
    assert js.publish.await_args.args[0] == "t.test.inbox.eric.ab12"


async def test_a_message_carries_its_id_for_server_side_dedup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, _ = _wired(monkeypatch)
    message = Message(from_user="kai", to_user="eric:ab12", body="hi")
    await relay.deliver(message)
    assert js.publish.await_args.kwargs["headers"] == {"Nats-Msg-Id": str(message.id)}


async def test_a_broadcast_is_published_to_the_user_subject_and_pokes_the_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, nc = _wired(monkeypatch)
    await relay.deliver(Message(from_user="kai", to_user="eric", body="hi"))
    assert js.publish.await_args.args[0] == "t.test.inbox.eric"
    assert nc.publish.await_args.args[0] == "t.test.notify.eric"


async def test_a_targeted_message_wakes_the_talk_listener_with_its_sender(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, nc = _wired(monkeypatch)
    await relay.deliver(
        Message(from_user="kai", to_user="eric:ab12", body="hi"), sender_key="kai:cd34"
    )
    subject, payload = nc.publish.await_args.args
    assert subject == "t.talk.notify.eric:ab12"
    assert json.loads(payload)["from_key"] == "kai:cd34"


async def test_a_sender_key_naming_another_user_is_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, nc = _wired(monkeypatch)
    await relay.deliver(
        Message(from_user="kai", to_user="eric:ab12", body="hi"), sender_key="mal:cd34"
    )
    assert "from_key" not in json.loads(nc.publish.await_args.args[1])


async def test_a_failed_poke_never_fails_the_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, nc = _wired(monkeypatch)
    nc.publish.side_effect = OSError("down")
    await relay.deliver(Message(from_user="kai", to_user="eric:ab12", body="hi"))
    assert js.publish.await_count == 1
