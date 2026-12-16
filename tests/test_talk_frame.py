"""An outgoing talk frame: its wire form, its size bound, and where it goes."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.talk_frame import TalkFrame
from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from biff.wire.talk_types import MAX_BODY_LEN

if TYPE_CHECKING:
    from pathlib import Path


def _frame(body: str = "hi") -> TalkFrame:
    return TalkFrame(
        ntype="message",
        from_user="kai",
        from_tty="tty1",
        from_key="kai:kaihex01",
        to_key="eric:erichex1",
        body=body,
    )


def test_the_payload_names_both_sessions_and_the_body() -> None:
    assert json.loads(_frame().payload()) == {
        "type": "message",
        "from": "kai",
        "from_tty": "tty1",
        "body": "hi",
        "from_key": "kai:kaihex01",
        "to_key": "eric:erichex1",
    }


def test_a_long_body_is_cut_to_the_limit() -> None:
    body = json.loads(_frame("x" * (MAX_BODY_LEN + 50)).payload())["body"]
    assert len(body) == MAX_BODY_LEN


async def test_it_goes_to_the_peers_subject_on_the_nats_relay() -> None:
    relay = MagicMock(spec=NatsRelay)
    nc = AsyncMock()
    relay.get_nc = AsyncMock(return_value=nc)
    relay.talk_notify_subject = MagicMock(return_value="talk.eric")
    frame = _frame()
    handoff = Handoff()
    await frame.publish(relay, handoff)
    relay.talk_notify_subject.assert_called_once_with("eric:erichex1")
    nc.publish.assert_awaited_once_with("talk.eric", frame.payload())
    assert handoff.marked


async def test_a_publish_that_could_not_dial_never_reached_the_connection() -> None:
    relay = MagicMock(spec=NatsRelay)
    relay.get_nc = AsyncMock(side_effect=TimeoutError)
    handoff = Handoff()
    with pytest.raises(TimeoutError):
        await _frame().publish(relay, handoff)
    assert not handoff.marked


async def test_a_subject_that_cannot_be_named_never_reached_the_connection() -> None:
    """A peer address the relay rejects fails before the frame is handed over."""
    relay = MagicMock(spec=NatsRelay)
    nc = AsyncMock()
    relay.get_nc = AsyncMock(return_value=nc)
    relay.talk_notify_subject = MagicMock(side_effect=ValueError("bad tty"))
    handoff = Handoff()
    with pytest.raises(ValueError, match="bad tty"):
        await _frame().publish(relay, handoff)
    assert not handoff.marked
    nc.publish.assert_not_awaited()


async def test_a_publish_cut_off_by_the_connection_had_reached_it() -> None:
    relay = MagicMock(spec=NatsRelay)
    nc = AsyncMock()
    nc.publish.side_effect = asyncio.CancelledError
    relay.get_nc = AsyncMock(return_value=nc)
    relay.talk_notify_subject = MagicMock(return_value="talk.eric")
    handoff = Handoff()
    with pytest.raises(asyncio.CancelledError):
        await _frame().publish(relay, handoff)
    assert handoff.marked


async def test_a_relay_that_cannot_publish_talk_sends_nothing(tmp_path: Path) -> None:
    await _frame().publish(LocalRelay(tmp_path), Handoff())
