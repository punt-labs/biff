"""Which relay frames wake a session's poll."""

from __future__ import annotations

import json
from dataclasses import dataclass

import pytest

from biff.daemon.operations.wake_pokes import WakePokes


@dataclass(frozen=True)
class _Msg:
    data: bytes


async def _woken(pokes: WakePokes, handler_name: str, data: bytes) -> bool:
    with pokes.wakes.listen() as flag:
        await getattr(pokes, handler_name)(_Msg(data))
        return flag.is_set()


@pytest.mark.parametrize(
    "data",
    [b"", b"not json", b"[1]", b'{"type": "mystery"}', b'{"body": "hi"}'],
)
async def test_a_frame_without_a_talk_type_wakes_the_poll(data: bytes) -> None:
    assert await _woken(WakePokes(), "on_talk", data)


async def test_a_modeled_talk_frame_does_not_wake_the_poll() -> None:
    frame = json.dumps({"type": "message", "from": "a", "body": "b"}).encode()
    assert not await _woken(WakePokes(), "on_talk", frame)


async def test_a_payload_less_poke_wakes_the_poll() -> None:
    assert await _woken(WakePokes(), "on_poke", b"")
