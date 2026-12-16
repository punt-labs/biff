"""Talk lines and accepts that race each other through one session.

A relay whose sends stall on a gate lets each test hold a publish in flight
while another call runs, the way a slow dial does in biffd: the order frames
reach the relay and the report each call gives are then checked.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Self, final

import pytest

import biff.daemon.operations.talk as talk_commands
from biff.daemon.operations._talk_accept import Acceptance
from biff.daemon.operations._talk_target import TalkTarget
from biff.daemon.operations.cli_context import CliContext
from biff.daemon.operations.talk import TalkEnding
from biff.daemon.operations.talk_read import TalkReadout
from biff.relay import LocalRelay
from biff.wire.line_report import LineReport
from biff.wire.log_hint import LOG_HINT
from biff.wire.models import BiffConfig
from biff.wire.talk_types import TalkPhase

if TYPE_CHECKING:
    from pathlib import Path

    from biff.wire.command_result import CommandResult

_KAI = "kai:kaihex01"
_ZED = "zed:zzzhex01"  # above kai's key: kai does not auto-accept zed's invite


@final
class _Connection:
    """A NATS connection whose publishes record frames, stalling when gated."""

    __slots__ = ("_relay",)

    _relay: _Relay

    def __new__(cls, relay: _Relay) -> Self:
        self = super().__new__(cls)
        self._relay = relay
        return self

    async def publish(self, _subject: str, payload: bytes) -> None:
        frame = json.loads(payload)
        relay = self._relay
        if frame["type"] in relay.stall:
            await relay.gate.wait()
        if frame["type"] in relay.cut_after_handoff:
            raise asyncio.CancelledError
        relay.log.append((frame["type"], frame["body"]))


class _Relay(LocalRelay):
    """A local relay that carries talk; ``stall`` names the frame types that wait.

    ``cut_after_handoff`` names the frame types whose publish is cut off once
    handed to the connection; ``cut_while_dialling`` cuts every publish off
    before it reaches one.  ``dial_gate`` holds the next dial only, until it is
    set; ``held_dial`` then says how that dial ends: ``"ok"``, ``"cut"``
    (cancelled) or ``"fail"`` (a relay error).
    """

    log: list[tuple[str, str]]
    gate: asyncio.Event
    stall: set[str]
    cut_after_handoff: set[str]
    cut_while_dialling: bool
    dial_gate: asyncio.Event | None
    held_dial: str

    def __new__(cls, data_dir: Path) -> Self:
        self = super().__new__(cls, data_dir)
        self.log = []
        self.gate = asyncio.Event()
        self.stall = {"message"}
        self.cut_after_handoff = set()
        self.cut_while_dialling = False
        self.dial_gate = None
        self.held_dial = "ok"
        return self

    def dial_held(self) -> bool:
        """Whether a dial took the gate and waits on it."""
        return self.dial_gate is None

    @staticmethod
    def talk_notify_subject(session_key: str) -> str:
        return f"talk.{session_key}"

    async def get_nc(self) -> _Connection:
        gate, self.dial_gate = self.dial_gate, None
        if gate is not None:
            await gate.wait()
            if self.held_dial == "cut":
                raise asyncio.CancelledError
            if self.held_dial == "fail":
                msg = "relay unreachable"
                raise TimeoutError(msg)
        elif self.cut_while_dialling:
            raise asyncio.CancelledError
        return _Connection(self)


@pytest.fixture
def relay(tmp_path: Path) -> _Relay:
    return _Relay(tmp_path)


def _kai(relay: _Relay) -> CliContext:
    return CliContext(
        relay=relay,
        config=BiffConfig(user="kai", repo_name="test"),
        session_key=_KAI,
        user="kai",
        tty="kaihex01",
        tty_name="tty1",
    )


def _from_zed(ntype: str, body: str = "") -> dict[str, object]:
    return {
        "type": ntype,
        "from": "zed",
        "from_tty": "tty9",
        "from_key": _ZED,
        "to_key": _KAI,
        "body": body,
    }


def _sent(line: str) -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": "zed:tty9", "outcome": "sent"}
    )


async def _settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


async def test_a_typed_line_a_concurrent_read_sent_is_reported_to_its_sender(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    kai.talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    kai.talk.queue_line("first")
    read = asyncio.create_task(TalkReadout.take(kai))
    await _settle()
    line = asyncio.create_task(
        talk_commands.send_line(kai, to_key=_ZED, display="zed:tty9", message="second")
    )
    await _settle()
    relay.gate.set()
    readout, result = await read, await line
    assert relay.log == [("message", "first"), ("message", "second")]
    assert readout.reports == (_sent("first"),)
    assert not result.error, result.text
    assert "Sent to zed:tty9" in result.text


async def test_an_accepts_line_goes_after_the_accept(relay: _Relay) -> None:
    kai = _kai(relay)
    talk = kai.talk
    talk.begin_invite(
        partner="zed", partner_tty="tty9", partner_key=_ZED, opening="first"
    )
    talk.receive(_from_zed("invite"))
    talk.drain_for_agent()
    talk.receive(_from_zed("accept"))
    drain = asyncio.create_task(talk.lines.sending())
    await _settle()
    consumed = talk.inbox.consume_pending_invite("zed")
    assert consumed is not None
    acceptance = Acceptance(talk, "zed:tty9", "mine")
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    accept = asyncio.create_task(acceptance.publish(_ZED, consumed))
    await _settle()
    relay.gate.set()
    await drain
    await accept
    assert relay.log == [("message", "first"), ("accept", ""), ("message", "mine")]


async def test_a_new_talks_line_waits_for_the_ended_talks_line_in_flight(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    talk = kai.talk
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    talk.queue_line("old talk line")
    old = asyncio.create_task(talk.send_queued())
    await _settle()
    talk.reset()
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    talk.queue_line("new talk line")
    new = asyncio.create_task(talk.send_queued())
    await _settle()
    assert talk.lines.outbox.in_flight is None
    relay.gate.set()
    await asyncio.gather(old, new)
    assert relay.log == [("message", "old talk line"), ("message", "new talk line")]


async def test_the_end_promises_no_report_a_read_already_took(relay: _Relay) -> None:
    kai = _kai(relay)
    talk = kai.talk
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    talk.queue_line("flying")
    sending = asyncio.create_task(talk.send_queued())
    await _settle()
    relay.stall.add("end")
    ending = asyncio.create_task(TalkEnding.begin(kai))
    await _settle()
    relay.stall.discard("message")
    relay.gate.set()
    await sending
    assert talk.lines.reports.take() == (_sent("flying"),)  # another client's read
    reply = (await ending).reply(talk)
    assert "on its way" not in reply.text, reply.text


async def test_an_accept_cut_off_after_the_handoff_keeps_the_talk(
    relay: _Relay,
) -> None:
    relay.cut_after_handoff.add("accept")
    kai = _kai(relay)
    talk = kai.talk
    talk.receive(_from_zed("invite"))
    talk.drain_for_agent()
    consumed = talk.inbox.consume_pending_invite("zed")
    assert consumed is not None
    acceptance = Acceptance(talk, "zed:tty9", "hello")
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    with pytest.raises(asyncio.CancelledError):
        await acceptance.publish(_ZED, consumed)
    assert (talk.phase, talk.peer.key) == (TalkPhase.CONNECTED, _ZED)
    assert talk.inbox.consume_pending_invite("zed") is None
    assert [entry.line for entry in talk.lines.outbox.waiting] == ["hello"]


async def test_an_accept_cut_off_before_the_handoff_rolls_back(relay: _Relay) -> None:
    kai = _kai(relay)
    talk = kai.talk
    talk.receive(_from_zed("invite"))
    talk.drain_for_agent()
    consumed = talk.inbox.consume_pending_invite("zed")
    assert consumed is not None
    acceptance = Acceptance(talk, "zed:tty9", "hello")
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    relay.cut_while_dialling = True
    with pytest.raises(asyncio.CancelledError):
        await acceptance.publish(_ZED, consumed)
    assert talk.phase is TalkPhase.IDLE
    assert talk.inbox.consume_pending_invite("zed") is not None


async def test_a_read_whose_sends_hit_a_bug_says_so(
    relay: _Relay, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay.stall.clear()
    kai = _kai(relay)
    kai.talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    kai.talk.queue_line("held")

    async def broken(_self: object) -> None:
        msg = "a bug, not a relay failure"
        raise ValueError(msg)

    monkeypatch.setattr(type(kai.talk), "send_queued_if_free", broken)
    readout = await TalkReadout.take(kai)
    text = readout.text()
    assert LOG_HINT in text, text
    assert "Couldn't confirm" not in text


_XAV = "xav:xxxhex01"


async def _accept_behind_an_old_line(
    kai: CliContext, line: str
) -> tuple[asyncio.Task[None], asyncio.Task[CommandResult]]:
    """Start zed's accept of *line* while an ended talk's line holds the lock."""
    talk = kai.talk
    talk.begin_connected(partner="old", partner_tty="tty2", partner_key="old:oldhex01")
    talk.queue_line("old line")
    old = asyncio.create_task(talk.send_queued())
    await _settle()
    talk.reset()
    talk.receive(_from_zed("invite"))
    talk.drain_for_agent()
    consumed = talk.inbox.consume_pending_invite("zed")
    assert consumed is not None
    acceptance = Acceptance(talk, "zed:tty9", line)
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    accept = asyncio.create_task(acceptance.publish(_ZED, consumed))
    await _settle()
    return old, accept


async def test_an_accept_cancelled_while_it_waits_for_the_lock_rolls_back(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    old, accept = await _accept_behind_an_old_line(kai, "hello")
    accept.cancel()
    with pytest.raises(asyncio.CancelledError):
        await accept
    relay.gate.set()
    await old
    talk = kai.talk
    assert talk.phase is TalkPhase.IDLE
    assert talk.inbox.consume_pending_invite("zed") is not None
    assert relay.log == [("message", "old line")]
    not_sent = LineReport.model_validate(
        {"line": "hello", "partner": "zed:tty9", "outcome": "not_sent"}
    )
    assert not_sent in talk.lines.reports.take()


async def test_an_accept_whose_talk_ended_while_it_waited_sends_nothing(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    talk = kai.talk
    old, accept = await _accept_behind_an_old_line(kai, "for zed only")
    talk.reset()
    talk.begin_invite(partner="xav", partner_tty="tty5", partner_key=_XAV)
    relay.gate.set()
    await old
    result = await accept
    assert relay.log == [("message", "old line")]
    assert talk.lines.outbox.waiting == ()
    assert result.error
    assert "was not sent: for zed only" in result.text, result.text
    assert "zed:tty9" in result.text
    assert talk.inbox.consume_pending_invite("zed") is not None


async def test_a_read_waits_for_an_ended_talks_line_and_sends_its_own(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    talk = kai.talk
    talk.begin_connected(partner="old", partner_tty="tty2", partner_key="old:oldhex01")
    talk.queue_line("old line")
    old = asyncio.create_task(talk.send_queued())
    await _settle()
    talk.reset()
    talk.begin_connected(partner="zed", partner_tty="tty9", partner_key=_ZED)
    talk.queue_line("new line")
    read = asyncio.create_task(TalkReadout.take(kai))
    await _settle()
    relay.gate.set()
    await old
    readout = await read
    assert relay.log == [("message", "old line"), ("message", "new line")]
    assert _sent("new line") in readout.reports


async def _invite_zed(kai: CliContext) -> None:
    await talk_commands.invite(
        kai,
        TalkTarget(
            user="zed",
            relay_key=_ZED,
            display="zed:tty9",
            resolve_tty="tty9",
            pending=None,
        ),
        message="hello",
    )


async def test_an_invite_cut_off_before_the_handoff_leaves_the_session_idle(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    relay.cut_while_dialling = True
    with pytest.raises(asyncio.CancelledError):
        await _invite_zed(kai)
    assert kai.talk.phase is TalkPhase.IDLE
    assert kai.talk.lines.reports.take() == (
        LineReport.model_validate(
            {"line": "hello", "partner": "zed:tty9", "outcome": "not_sent"}
        ),
    )


async def test_an_invite_cut_off_after_the_handoff_stays_out(relay: _Relay) -> None:
    kai = _kai(relay)
    relay.cut_after_handoff.add("invite")
    with pytest.raises(asyncio.CancelledError):
        await _invite_zed(kai)
    assert (kai.talk.phase, kai.talk.peer.key) == (TalkPhase.INVITING, _ZED)
    assert [entry.line for entry in kai.talk.lines.outbox.waiting] == ["hello"]


_AMY = "amy:amyhex01"  # below kai's key: kai auto-accepts amy's mutual invite


async def _invite_held(
    relay: _Relay, kai: CliContext, *, to: str = "zed", key: str = _ZED
) -> tuple[asyncio.Task[CommandResult], asyncio.Event]:
    """Start kai's invite of *to*, held while it dials; return it and its gate."""
    gate = relay.dial_gate = asyncio.Event()
    task = asyncio.create_task(
        talk_commands.invite(
            kai,
            TalkTarget(
                user=to,
                relay_key=key,
                display=f"{to}:tty9",
                resolve_tty="tty9",
                pending=None,
            ),
            message=f"hello {to}",
        )
    )
    await _settle()
    assert relay.dial_held(), "the invite is not dialling"
    return task, gate


def _another_talk(kai: CliContext) -> None:
    """Another call on the session ends the invite and invites xav instead."""
    kai.talk.reset()
    kai.talk.begin_invite(
        partner="xav", partner_tty="tty5", partner_key=_XAV, opening="hi xav"
    )


def _xav_untouched(kai: CliContext) -> None:
    talk = kai.talk
    assert (talk.phase, talk.peer.key) == (TalkPhase.INVITING, _XAV)
    assert [entry.line for entry in talk.lines.outbox.waiting] == ["hi xav"]


async def test_an_invite_cut_off_while_another_talk_began_leaves_it_alone(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    invite, gate = await _invite_held(relay, kai)
    _another_talk(kai)
    relay.held_dial = "cut"
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await invite
    _xav_untouched(kai)


async def test_an_invite_refused_while_another_talk_began_leaves_it_alone(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    invite, gate = await _invite_held(relay, kai)
    _another_talk(kai)
    relay.held_dial = "fail"
    gate.set()
    result = await invite
    _xav_untouched(kai)
    assert result.error
    assert "hi xav" not in result.text, result.text
    assert "hello zed" in result.text, result.text


async def test_an_invite_overtaken_by_another_talk_is_never_sent(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    invite, gate = await _invite_held(relay, kai)
    _another_talk(kai)
    gate.set()
    result = await invite
    assert relay.log == []
    _xav_untouched(kai)
    assert result.error
    assert "hi xav" not in result.text, result.text
    assert "hello zed" in result.text, result.text


async def _connected_by_amys_invite(
    relay: _Relay, kai: CliContext
) -> tuple[asyncio.Task[CommandResult], asyncio.Event]:
    """Kai invites amy; while it dials, amy's invite arrives and a read connects."""
    relay.stall.clear()
    invite, gate = await _invite_held(relay, kai, to="amy", key=_AMY)
    kai.talk.receive(
        {
            "type": "invite",
            "from": "amy",
            "from_tty": "tty9",
            "from_key": _AMY,
            "to_key": _KAI,
            "body": "",
        }
    )
    await TalkReadout.take(kai)
    assert (kai.talk.phase, kai.talk.peer.key) == (TalkPhase.CONNECTED, _AMY)
    return invite, gate


async def test_an_invite_cut_off_after_a_mutual_invite_connected_keeps_the_talk(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    invite, gate = await _connected_by_amys_invite(relay, kai)
    relay.held_dial = "cut"
    gate.set()
    with pytest.raises(asyncio.CancelledError):
        await invite
    assert (kai.talk.phase, kai.talk.peer.key) == (TalkPhase.CONNECTED, _AMY)
    assert relay.log == [("accept", ""), ("message", "hello amy")]


async def test_an_invite_a_mutual_invite_connected_first_is_never_sent(
    relay: _Relay,
) -> None:
    kai = _kai(relay)
    invite, gate = await _connected_by_amys_invite(relay, kai)
    gate.set()
    result = await invite
    assert (kai.talk.phase, kai.talk.peer.key) == (TalkPhase.CONNECTED, _AMY)
    assert relay.log == [("accept", ""), ("message", "hello amy")]
    assert not result.error, result.text


async def test_a_line_typed_while_an_accept_dials_waits_when_the_accept_fails(
    relay: _Relay,
) -> None:
    """A failed accept returns the session to its invite; no queued line goes."""
    kai = _kai(relay)
    talk = kai.talk
    talk.begin_invite(partner="zed", partner_tty="tty9", partner_key=_ZED, opening="hi")
    talk.receive(_from_zed("invite"))
    talk.drain_for_agent()
    pending = talk.inbox.pending_invites["zed"]
    relay.stall.clear()
    gate = relay.dial_gate = asyncio.Event()
    accept = asyncio.create_task(
        talk_commands.accept_invite(
            kai,
            TalkTarget(
                user="zed",
                relay_key=_ZED,
                display="zed:tty9",
                resolve_tty="tty9",
                pending=pending,
            ),
            message="m",
        )
    )
    await _settle()
    line = asyncio.create_task(
        talk_commands.send_line(kai, to_key=_ZED, display="zed:tty9", message="x")
    )
    await _settle()
    relay.held_dial = "fail"
    gate.set()
    accepted, typed = await accept, await line
    assert accepted.error, accepted.text
    assert relay.log == []
    assert (talk.phase, talk.peer.key) == (TalkPhase.INVITING, _ZED)
    assert [entry.line for entry in talk.lines.outbox.waiting] == ["hi", "m", "x"]
    assert typed.error, typed.text
    assert "goes when they accept your invite" in typed.text, typed.text
