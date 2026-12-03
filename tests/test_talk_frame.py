"""An outgoing talk frame: its wire form, its size bound, and where it goes."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from biff.talk_frame import TalkFrame
from biff.talk_types import MAX_BODY_LEN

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
    await frame.publish(relay)
    relay.talk_notify_subject.assert_called_once_with("eric:erichex1")
    nc.publish.assert_awaited_once_with("talk.eric", frame.payload())


async def test_a_relay_that_cannot_publish_talk_sends_nothing(tmp_path: Path) -> None:
    await _frame().publish(LocalRelay(tmp_path))
