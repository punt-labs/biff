"""Tests for ``biff.daemon.operations.talk_sender``:
the frames a session publishes to a peer."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.talk_sender import TalkSender
from biff.nats_relay import NatsRelay


def _subject(key: str) -> str:
    return f"biff.talk.notify.{key}"


def _sender() -> tuple[TalkSender, AsyncMock]:
    nc = AsyncMock()
    relay = MagicMock(spec=NatsRelay)
    relay.get_nc = AsyncMock(return_value=nc)
    relay.talk_notify_subject.side_effect = _subject
    sender = TalkSender(relay, user="kai", tty_name="tty1", key="kai:abc")
    return sender, nc


@pytest.mark.anyio
async def test_a_frame_names_the_session_it_comes_from() -> None:
    sender, nc = _sender()
    await sender.send_invite(to_key="eric:def", handoff=Handoff(), body="hi")
    subject, raw = nc.publish.call_args[0]
    assert subject == "biff.talk.notify.eric:def"
    assert json.loads(raw) == {
        "type": "invite",
        "from": "kai",
        "from_tty": "tty1",
        "body": "hi",
        "from_key": "kai:abc",
        "to_key": "eric:def",
    }


@pytest.mark.anyio
async def test_a_renamed_session_sends_its_new_name() -> None:
    sender, nc = _sender()
    sender.set_tty_name("review")
    await sender.send_end(to_key="eric:def")
    assert json.loads(nc.publish.call_args[0][1])["from_tty"] == "review"
