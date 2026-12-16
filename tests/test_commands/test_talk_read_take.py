"""A talk read loses nothing it took: not to a cancellation, not to a refused send.

A read drains the partner's lines off the talk state before it sends what is
owed.  If a send is cut off, the lines it drained must reach the next read; if
the mutual-invite accept it owes does not go out, the next read must try again,
or the partner stays stranded in a talk they never joined.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations.cli_context import CliContext
from biff.daemon.operations.talk_read import TalkReadout
from biff.daemon.operations.talk_sender import TalkSender
from biff.daemon.operations.talk_state import TalkState
from biff.relay import LocalRelay
from biff.wire.models import BiffConfig
from tests._unused import unused

if TYPE_CHECKING:
    from pathlib import Path

_KAI = "kai:kaihex01"
_ERIC = "eric:erichex1"
_HIGH = "zz:zzzzzzzz"
"""A key above eric's, so a mutual invite makes kai the side that accepts."""


def _ctx(tmp_path: Path, key: str = _KAI) -> CliContext:
    user, tty = key.split(":")
    return CliContext(
        relay=LocalRelay(tmp_path),
        config=BiffConfig(user=user, repo_name="t"),
        session_key=key,
        user=user,
        tty=tty,
        tty_name="tty1",
    )


def _frame(kind: str, to: str, body: str = "") -> dict[str, str]:
    return {
        "type": kind,
        "from": "eric",
        "from_tty": "tty2",
        "from_key": _ERIC,
        "body": body,
        "to_key": to,
    }


async def _cut_off(ctx: CliContext) -> None:
    """Start a read, and cancel it while its first send is under way."""
    task = asyncio.create_task(TalkReadout.take(ctx))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def _hang(_talk: TalkState, **_to: str) -> None:
    await asyncio.Event().wait()


async def test_a_line_a_cancelled_read_drained_reaches_the_next_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kai = _ctx(tmp_path)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC, opening="first"
    )
    kai.talk.receive(_frame("accept", _KAI))
    kai.talk.receive(_frame("message", _KAI, "you there?"))
    with monkeypatch.context() as patch:
        patch.setattr(TalkSender, "send_message", _hang)
        await _cut_off(kai)
    assert "you there?" in (await TalkReadout.take(kai)).text()


async def test_a_mutual_accept_a_cancelled_read_owed_is_sent_by_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kai = _ctx(tmp_path, _HIGH)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC, opening="first"
    )
    kai.talk.receive(_frame("invite", _HIGH, "wants to talk"))
    with monkeypatch.context() as patch:
        patch.setattr(TalkSender, "send_accept", _hang)
        await _cut_off(kai)
    sent: list[str] = []

    async def record(_talk: TalkState, *, to_key: str, handoff: Handoff) -> None:
        unused(handoff)
        sent.append(to_key)

    monkeypatch.setattr(TalkSender, "send_accept", record)
    later = await TalkReadout.take(kai)
    assert sent == [_ERIC]
    assert later.accept_published


async def test_a_mutual_accept_the_relay_refused_is_tried_again_by_the_next_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kai = _ctx(tmp_path, _HIGH)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC, opening="first"
    )
    kai.talk.receive(_frame("invite", _HIGH, "wants to talk"))

    async def refuse(_talk: TalkState, *, to_key: str, handoff: Handoff) -> None:
        unused(handoff)
        raise TimeoutError(to_key)

    with monkeypatch.context() as patch:
        patch.setattr(TalkSender, "send_accept", refuse)
        assert not (await TalkReadout.take(kai)).accept_published
    sent: list[str] = []

    async def record(_talk: TalkState, *, to_key: str, handoff: Handoff) -> None:
        unused(handoff)
        sent.append(to_key)

    monkeypatch.setattr(TalkSender, "send_accept", record)
    assert (await TalkReadout.take(kai)).accept_published
    assert sent == [_ERIC]
    sent.clear()
    await TalkReadout.take(kai)
    assert sent == [], "an accept that went out is not sent again"


async def test_a_read_that_drained_a_hangup_sends_nothing_it_could_lose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The hangup reset the talk: nothing is owed, so nothing can cut the read off.

    A requeued end frame would be dropped by the next drain, which is no longer
    connected, so the hangup must be reported by the read that took it.
    """
    kai = _ctx(tmp_path)

    async def quiet(_talk: TalkState, **_to: str) -> None:
        return None

    monkeypatch.setattr(TalkSender, "send_message", quiet)
    kai.talk.begin_invite(partner="eric", partner_tty="tty2", partner_key=_ERIC)
    kai.talk.receive(_frame("accept", _KAI))
    await TalkReadout.take(kai)
    kai.talk.receive(_frame("message", _KAI, "bye now"))
    kai.talk.receive(_frame("end", _KAI))

    async def cut_off(_ctx: CliContext) -> bool:
        raise asyncio.CancelledError

    monkeypatch.setattr(TalkReadout, "publish_owed_accept", cut_off)
    text = (await TalkReadout.take(kai)).text()
    assert "bye now" in text
    assert "eric" in text
    assert "Couldn't confirm" not in text


async def test_a_hangup_read_does_not_say_the_partner_may_not_have_joined(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A talk that ended owes no accept: its read reports the hangup, nothing else."""
    kai = _ctx(tmp_path)

    async def quiet(_talk: TalkState, **_to: str) -> None:
        return None

    monkeypatch.setattr(TalkSender, "send_message", quiet)
    kai.talk.begin_invite(partner="eric", partner_tty="tty2", partner_key=_ERIC)
    kai.talk.receive(_frame("accept", _KAI))
    await TalkReadout.take(kai)
    kai.talk.receive(_frame("end", _KAI))
    readout = await TalkReadout.take(kai)
    assert readout.accept_published
    assert "ended the conversation" in readout.text()
    assert "Couldn't confirm" not in readout.text()
