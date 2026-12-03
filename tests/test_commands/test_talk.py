"""Humble-object tests for the shared talk command layer (biff.commands.talk).

Each action is called directly on a ``CliContext`` backed by a ``LocalRelay`` —
no subprocess, no NATS, no mocking (PL-TT-5).  ``LocalRelay``'s talk publish is
a no-op, so these cover the state-machine orchestration and the
``CommandResult`` contract; the transient publish-failure paths (which need an
injectable relay that raises on publish) live in
``tests/test_server/test_talk.py``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast
from unittest.mock import MagicMock

import anyio
import pytest

import biff.commands.talk as talk_commands
import biff.daemon.talk_methods as talk_methods
import biff.server.tools.talk as mcp_talk
from biff.cli_context import CliContext
from biff.commands._result import CommandResult
from biff.commands.talk_read import TalkReadout
from biff.daemon.params import Params
from biff.daemon.talk_channel import TalkChannel
from biff.daemon.talk_methods import TalkMethods
from biff.invite_expiry import PENDING_INVITE_TTL
from biff.line_report import LineReport
from biff.log_hint import LOG_HINT
from biff.models import BiffConfig, UserSession
from biff.pending_invites import MAX_PENDING_INVITES
from biff.relay import LocalRelay
from biff.talk_frame import Handoff, TalkFrame
from biff.talk_outbox import Outgoing
from biff.talk_state import TalkState
from biff.talk_types import MAX_BODY_LEN, TalkPhase

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.relay import Relay
    from biff.server.state import ServerState
    from biff.talk_types import PendingInvite

_KAI_KEY = "kai:kaihex01"
_ERIC_KEY = "eric:erichex1"


@pytest.fixture()
def relay(tmp_path: Path) -> LocalRelay:
    """Fresh LocalRelay backed by tmp_path — talk publish is a no-op here."""
    return LocalRelay(tmp_path)


@pytest.fixture()
def kai(relay: LocalRelay) -> CliContext:
    """CliContext for user 'kai' with a deterministic session key and tty name."""
    return CliContext(
        relay=relay,
        config=BiffConfig(user="kai", repo_name="test"),
        session_key=_KAI_KEY,
        user="kai",
        tty="kaihex01",
        tty_name="tty1",
    )


async def _register_eric(relay: Relay) -> None:
    """Register eric's session so kai can resolve and address it."""
    await relay.update_session(
        UserSession(user="eric", tty="erichex1", tty_name="tty2", repo="test")
    )


async def _unreachable(*_args: object, **_kwargs: object) -> None:
    msg = "relay unreachable"
    raise TimeoutError(msg)


async def _broken(*_args: object, **_kwargs: object) -> None:
    msg = "a bug, not a relay failure"
    raise ValueError(msg)


async def _broken_after_handoff(*_args: object, handoff: Handoff, **_kw: str) -> None:
    """A bug that strikes once the line reached the connection."""
    handoff.mark()
    msg = "a bug, not a relay failure"
    raise ValueError(msg)


async def _cut_off_after_handoff(*_args: object, handoff: Handoff, **_kw: str) -> None:
    """A cancellation that strikes once the frame reached the connection."""
    handoff.mark()
    raise asyncio.CancelledError


def _waiting(kai: CliContext) -> list[str]:
    """The lines kai's talk has not sent yet, in the order they go."""
    return [entry.line for entry in kai.talk.lines.outbox.waiting]


def _went(line: str) -> str:
    return f"Your line went to eric:tty2: {line}"


def _not_sent(line: str) -> str:
    return f"⚠ Your line to eric:tty2 was not sent: {line}"


def _maybe(line: str) -> str:
    return f"⚠ Your line to eric:tty2 may not have been sent: {line}"


def _owed(line: str) -> str:
    return (
        "Your line to eric:tty2 has not gone yet; "
        f"talk_read reports when it does: {line}"
    )


def _on_accept(line: str) -> str:
    return f"Your line to eric:tty2 goes when they accept: {line}"


class _Wire:
    """Records the lines and accepts kai publishes; either can wait on a gate.

    A line waits on its gate once it reached the connection, so a line cut off
    there may have gone; an accept waits before, so one cut off there did not.
    Every other frame (invite, end, withdraw) is recorded in ``others`` on its
    way to the relay, so a test can say no frame beyond these went.  ``order``
    lists every line and accept as ``(kind, to_key, body)`` in the order their
    publishes finished, so a test can say which went first without timing.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.lines: list[tuple[str, str]] = []
        self.accepts: list[str] = []
        self.others: list[tuple[str, str]] = []
        self.order: list[tuple[str, str, str]] = []
        self.line_gate: asyncio.Event | None = None
        self.accept_gate: asyncio.Event | None = None
        self.line_entered = asyncio.Event()
        wire = self

        async def send_message(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            wire.line_entered.set()
            handoff.mark()
            if wire.line_gate is not None:
                await wire.line_gate.wait()
            wire.lines.append((to_key, body))
            wire.order.append(("message", to_key, body))

        async def send_accept(
            _state: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            if wire.accept_gate is not None:
                await wire.accept_gate.wait()
            wire.accepts.append(to_key)
            wire.order.append(("accept", to_key, ""))

        publish = TalkFrame.publish

        async def recorded(frame: TalkFrame, relay: Relay, handoff: Handoff) -> None:
            wire.others.append((frame.ntype, frame.to_key))
            await publish(frame, relay, handoff)

        monkeypatch.setattr(TalkState, "send_message", send_message)
        monkeypatch.setattr(TalkState, "send_accept", send_accept)
        monkeypatch.setattr(TalkFrame, "publish", recorded)

    async def entered(self) -> None:
        """Wait, at most five seconds, for a line to reach the connection."""
        async with asyncio.timeout(5):
            await self.line_entered.wait()


async def _until_accept_begins(kai: CliContext, partner: str = "eric") -> None:
    """Wait, at most five seconds, for an accept to consume *partner*'s invite."""
    async with asyncio.timeout(5):
        while partner in kai.talk.pending_invites:
            await asyncio.sleep(0)


async def _until_in_flight(kai: CliContext) -> None:
    """Wait, at most five seconds, for the outbox to start publishing a line."""
    async with asyncio.timeout(5):
        while kai.talk.lines.outbox.in_flight is None:
            await asyncio.sleep(0)


async def _accept_eric(kai: CliContext, message: str) -> CommandResult:
    pending = kai.talk.pending_invites["eric"]
    return await talk_commands.accept_invite(
        kai,
        user="eric",
        pending=pending,
        relay_key=_ERIC_KEY,
        display="eric:tty2",
        resolve_tty="tty2",
        message=message,
    )


def _eric_accepts_kais_invite(kai: CliContext) -> None:
    """Both invited each other; eric's accept of kai's invite reaches kai."""
    kai.talk.receive(
        {
            "type": "accept",
            "from": "eric",
            "from_tty": "tty2",
            "from_key": _ERIC_KEY,
            "body": "",
            "to_key": _KAI_KEY,
        }
    )


def _feed_invite_from_eric(kai: CliContext) -> PendingInvite:
    """Deliver an invite from eric and drain it into kai's pending set."""
    kai.talk.receive(
        {
            "type": "invite",
            "from": "eric",
            "from_tty": "tty2",
            "from_key": _ERIC_KEY,
            "body": "wants to talk",
            "to_key": _KAI_KEY,
        }
    )
    kai.talk.drain_for_agent()
    return kai.talk.pending_invites["eric"]


class TestInvite:
    async def test_idle_invite_sets_inviting_phase(self, kai: CliContext) -> None:
        result = await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="",
        )
        assert not result.error
        assert "invite sent to eric:tty2" in result.text.lower()
        assert kai.talk.phase is TalkPhase.INVITING
        assert kai.talk.partner_key == _ERIC_KEY


class TestAcceptInvite:
    async def test_accept_connects_and_consumes(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        pending = _feed_invite_from_eric(kai)
        result = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="",
        )
        assert not result.error
        assert "connected to eric:tty2" in result.text.lower()
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert kai.talk.partner_key == _ERIC_KEY
        assert kai.talk.pending_invites == {}  # one-shot
        # talk.tex RespondToInvite: no line given, so the talk owes none and
        # sends none; the accept is the only frame.
        assert (wire.accepts, wire.lines, wire.others) == ([_ERIC_KEY], [], [])
        assert _waiting(kai) == []

    async def test_accept_with_opening_message_notes_it(self, kai: CliContext) -> None:
        pending = _feed_invite_from_eric(kai)
        result = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="on my way",
        )
        assert _went("on my way") in result.text
        assert kai.talk.phase is TalkPhase.CONNECTED

    @pytest.mark.parametrize(
        ("message", "sent"),
        [("second", ["first", "second"]), ("", ["first"]), ("first", ["first"])],
        ids=["both", "invite-only", "same-line-once"],
    )
    async def test_a_glare_accept_sends_the_invites_line_then_its_own(
        self,
        kai: CliContext,
        monkeypatch: pytest.MonkeyPatch,
        message: str,
        sent: list[str],
    ) -> None:
        """Both invited each other: every line goes, the invite's first.

        A line the same as the invite's goes once.  talk.tex
        RespondToInviteWhileInviting, SendQueued.
        """
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        result = await _accept_eric(kai, message)
        assert not result.error
        # eric connects when the accept arrives, so every line follows it.
        assert wire.order == [
            ("accept", _ERIC_KEY, ""),
            *(("message", _ERIC_KEY, line) for line in sent),
        ]
        assert [note for note in result.notes if "went" in note] == [
            _went(line) for line in sent
        ]
        assert _waiting(kai) == []
        assert (await TalkReadout.take(kai)).reports == ()  # the reply took them

    async def test_an_accept_during_the_opening_send_keeps_that_lines_report(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first line is on its way when the re-accept comes: it goes first.

        The accept waits for the send in flight, so its own line never overtakes
        it, and the first line's report is left for the next read.
        """
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.lines.sending())  # what the feed runs
        await wire.entered()
        accepting = asyncio.create_task(_accept_eric(kai, "second"))
        await _until_accept_begins(kai)
        # A line typed while the accept waits joins the send in flight.
        kai.talk.queue_line("third")
        typing = asyncio.create_task(kai.talk.lines.sending())
        wire.line_gate.set()
        await sending
        result = await accepting
        await typing
        # The accept goes only once the send in flight drained, and its own
        # line follows it: publish order, not timing, is the proof.
        assert wire.order == [
            ("message", _ERIC_KEY, "first"),
            ("message", _ERIC_KEY, "third"),
            ("accept", _ERIC_KEY, ""),
            ("message", _ERIC_KEY, "second"),
        ]
        assert _went("second") in result.text
        assert _went("first") not in result.text
        assert _went("first") in (await TalkReadout.take(kai)).text()

    async def test_an_accept_after_the_opening_went_keeps_that_lines_report(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()
        await _accept_eric(kai, "second")
        assert wire.lines == [(_ERIC_KEY, "first"), (_ERIC_KEY, "second")]
        assert _went("first") in (await TalkReadout.take(kai)).text()

    async def test_a_talk_ended_during_the_accept_sends_no_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex LocalEnd: the end reports the queued line; it never goes."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "hello"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        result = await accepting
        assert wire.lines == []
        assert kai.talk.phase is TalkPhase.IDLE
        assert "the talk has since ended" in result.text
        assert result.error
        assert _not_sent("hello") in end.text
        assert "hello" not in result.text  # named once, by the end

    async def test_a_talk_ended_and_begun_again_during_the_accept_sends_no_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new talk with the same partner is not the talk the accept joined."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "hello"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="new"
        )
        wire.accept_gate.set()
        result = await accepting
        assert wire.lines == []
        assert result.error
        assert _not_sent("hello") in end.text
        assert "Connected to" not in result.text
        assert _waiting(kai) == ["new"]

    async def test_a_refused_first_line_goes_again_before_a_re_accepts_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex SettleRefused: a refused line stays at the head of the queue."""
        sent: list[str] = []
        first_in_flight, release = asyncio.Event(), asyncio.Event()

        async def send_message(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            del to_key
            if body == "first" and not first_in_flight.is_set():
                first_in_flight.set()
                await release.wait()
                msg = "relay unreachable"
                raise TimeoutError(msg)
            sent.append(body)

        async def send_accept(
            _state: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            del to_key
            sent.append("accept")

        monkeypatch.setattr(TalkState, "send_message", send_message)
        monkeypatch.setattr(TalkState, "send_accept", send_accept)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.lines.sending())
        await asyncio.wait_for(first_in_flight.wait(), 5)
        accepting = asyncio.create_task(_accept_eric(kai, "second"))
        await _until_accept_begins(kai)  # the accept now waits for the lock
        release.set()
        await sending
        result = await accepting
        text = (await TalkReadout.take(kai)).text()
        # "first" was refused before the accept took the lock, so it goes again
        # after the accept, ahead of the accept's own line.
        assert sent == ["accept", "first", "second"]
        assert _waiting(kai) == []
        # The accept took the session lock after the refusal put "first" back,
        # so its reply names both lines it sent; the read names neither again.
        assert _went("first") in result.text
        assert _went("second") in result.text
        assert "first" not in text
        assert "⚠" not in result.text + text

    def _connected_with_a_line_owed(self, kai: CliContext) -> PendingInvite:
        """Connected to eric, our first line still owed, and eric's invite pending."""
        pending = _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        _eric_accepts_kais_invite(kai)
        kai.talk.drain_for_agent()
        kai.talk.restore_pending_invite(pending)
        return pending

    async def test_a_failed_re_accept_keeps_the_talk_and_its_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The talk was live before the re-accept; a failed publish must not end it.

        talk.tex RespondToInviteWhileConnected: a failed publish leaves the talk,
        and the live talk still sends the line it owes.
        """
        self._connected_with_a_line_owed(kai)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert result.error
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert wire.lines == [(_ERIC_KEY, "hi")]
        assert "still connected" in result.text
        assert "eric" in kai.talk.pending_invites
        assert _went("hi") in (await TalkReadout.take(kai)).text()

    async def test_a_failed_re_accept_names_its_own_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex RespondToInviteWhileConnected: its line joins the live talk."""
        self._connected_with_a_line_owed(kai)
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "new line")
        assert result.error
        assert "still connected" in result.text
        assert wire.lines == [(_ERIC_KEY, "hi"), (_ERIC_KEY, "new line")]
        assert _went("new line") in result.text

    async def test_a_re_accept_sends_the_owed_first_line_before_its_own(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Connected, first line owed: a re-accept's line never goes before it."""
        self._connected_with_a_line_owed(kai)
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        result = await _accept_eric(kai, "typed")
        assert not result.error
        assert sent == ["hi", "typed"]

    async def test_a_re_accept_line_waits_while_the_first_line_cannot_go(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The relay refuses the owed first line: the re-accept's line is not sent."""
        self._connected_with_a_line_owed(kai)
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if body == "hi":
                raise TimeoutError(to_key)
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        result = await _accept_eric(kai, "typed")
        assert result.error
        assert sent == []
        assert _waiting(kai) == ["hi", "typed"]
        assert _owed("typed") in result.text

    @pytest.mark.parametrize("reconnected", [False, True])
    async def test_a_re_accept_line_is_not_sent_once_the_talk_ends(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, *, reconnected: bool
    ) -> None:
        """The talk ends while the owed first line is sent: its line stays home.

        A new invite to the same partner holding its own first line is not the
        talk this accept was made in, so it is neither "connected" nor asked to
        take the line again.
        """
        self._connected_with_a_line_owed(kai)
        gate = asyncio.Event()
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if body == "hi":
                await gate.wait()
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "typed"))
        await _until_in_flight(kai)
        kai.talk.reset()  # a talk_end from another call
        if reconnected:
            kai.talk.begin_invite(
                partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="new"
            )
        gate.set()
        result = await accepting
        assert "typed" not in sent
        assert result.error
        assert "Connected" not in result.text
        assert "ended" in result.text
        assert _not_sent("typed") in result.text

    async def test_a_failed_accept_whose_invite_the_full_list_dropped_says_so(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Newer inviters filled the list: "try again" would send a new invite.

        The invite put back is the oldest, so the cap drops it; the reply must
        not send the user to retry an accept that no longer exists.
        """
        _feed_invite_from_eric(kai)

        async def refused_once_the_list_filled(
            _talk: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            for n in range(MAX_PENDING_INVITES):
                kai.talk.receive(
                    {
                        "type": "invite",
                        "from": f"u{n:03d}",
                        "from_tty": "tty9",
                        "from_key": f"u{n:03d}:key{n:05d}",
                        "body": "",
                        "to_key": _KAI_KEY,
                    }
                )
            kai.talk.drain_for_agent()
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_once_the_list_filled)
        result = await _accept_eric(kai, "")
        assert len(kai.talk.pending_invites) == MAX_PENDING_INVITES
        assert "eric" not in kai.talk.pending_invites
        assert result.error
        assert "try again" not in result.text
        assert "dropped from your full list of invites" in result.text
        assert "invite you again" in result.text

    async def test_a_failed_accept_whose_invite_expired_says_so(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An invite past its deadline is gone because it expired, not a full list."""
        clock = [1000.0]
        monkeypatch.setattr("biff.talk_state.time.monotonic", lambda: clock[0])
        _feed_invite_from_eric(kai)

        async def refused_after_the_deadline(
            _talk: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            clock[0] += PENDING_INVITE_TTL
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_after_the_deadline)
        result = await _accept_eric(kai, "")
        assert "eric" not in kai.talk.pending_invites
        assert result.error
        assert "try again" not in result.text
        assert "full list" not in result.text
        assert "their invite expired, so ask them to invite you again" in result.text

    async def test_an_accept_whose_invite_is_gone_connects_nothing(
        self, kai: CliContext
    ) -> None:
        """The invite went (it aged out) before the accept could take it.

        Connecting would join a talk no invite asked for, and a failure would
        then say "try again", which sends a new invite.
        """
        pending = _feed_invite_from_eric(kai)
        assert kai.talk.consume_pending_invite("eric") is not None
        result = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="hi",
        )
        assert result.error
        assert kai.talk.phase is TalkPhase.IDLE
        assert "eric's invite is gone, so ask them to invite you again" in result.text

    async def test_a_failed_accept_reads_the_newer_invite_once(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The newer invite may age out between two looks; the reply needs one.

        The answer to the put-back carries the invite listed, so the reply
        never looks the newer invite up again.
        """
        _feed_invite_from_eric(kai)

        async def refused_after_a_newer_invite(
            talk: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            talk.receive(
                {
                    "type": "invite",
                    "from": "eric",
                    "from_tty": "tty3",
                    "from_key": "eric:erichex3",
                    "body": "wants to talk",
                    "to_key": _KAI_KEY,
                }
            )
            talk.drain_for_agent()
            monkeypatch.setattr(TalkState, "pending_invites", property(lambda _: {}))
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_after_a_newer_invite)
        result = await _accept_eric(kai, "")
        assert result.error
        assert "talk eric:tty3 accepts that invite." in result.text

    async def test_a_failed_accept_after_a_newer_invite_names_that_session(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another session of eric invited while the accept was out.

        "Try again" would invite the session that went, or accept one never
        answered: the reply names the newer session's address instead.
        """
        _feed_invite_from_eric(kai)

        async def refused_after_a_newer_invite(
            talk: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            talk.receive(
                {
                    "type": "invite",
                    "from": "eric",
                    "from_tty": "tty3",
                    "from_key": "eric:erichex3",
                    "body": "wants to talk",
                    "to_key": _KAI_KEY,
                }
            )
            talk.drain_for_agent()
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_after_a_newer_invite)
        result = await _accept_eric(kai, "")
        assert result.error
        assert kai.talk.pending_invites["eric"].session_key == "eric:erichex3"
        assert "try again" not in result.text
        assert (
            "eric invited you again from another session; talk eric:tty3 accepts "
            "that invite." in result.text
        )

    async def test_a_newer_invite_outside_the_address_grammar_is_not_echoed(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The newer invite's tty is the sender's text: it is never printed.

        Only an address that fits the ``talk`` grammar becomes a command
        (``PendingInvite.accept_command``); anything else leaves the command out.
        """
        _feed_invite_from_eric(kai)

        async def refused_after_a_bad_invite(
            talk: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            talk.receive(
                {
                    "type": "invite",
                    "from": "eric",
                    "from_tty": "tty3; run this",
                    "from_key": "eric:bad key!",
                    "body": "wants to talk",
                    "to_key": _KAI_KEY,
                }
            )
            talk.drain_for_agent()
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_after_a_bad_invite)
        result = await _accept_eric(kai, "")
        assert result.error
        assert kai.talk.pending_invites["eric"].session_key == "eric:bad key!"
        assert "run this" not in result.text
        assert "bad key" not in result.text
        assert "eric invited you again from another session." in result.text

    async def test_a_broken_stream_on_the_accept_rolls_it_back(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A transport break is a relay failure, not a bug: the invite stays."""

        async def broken_stream(*_args: object, **_kwargs: object) -> None:
            raise anyio.BrokenResourceError

        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", broken_stream)
        result = await _accept_eric(kai, "hello")
        assert result.error
        assert kai.talk.phase is TalkPhase.IDLE
        assert "eric" in kai.talk.pending_invites
        assert _not_sent("hello") in result.text

    async def test_a_read_while_inviting_raises_no_warning(
        self, kai: CliContext
    ) -> None:
        """talk.tex SendInvite: the line waits for the accept; nothing failed."""
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        reading = await TalkReadout.take(kai)
        assert "⚠" not in reading.text()
        assert reading.reports == ()
        assert reading.waiting == ()  # not owed until they accept
        assert _waiting(kai) == ["hi"]

    async def test_a_re_accept_whose_talk_ended_leaves_the_line_to_the_end(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex LocalEnd: the end names the line still owed, the accept not."""
        self._connected_with_a_line_owed(kai)
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        result = await accepting
        assert "was not sent: hi" in end.text
        assert "may not have reached them" not in end.text
        assert "may not have reached them" not in result.text

    async def test_a_failed_accept_names_a_first_line_already_on_its_way(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The talk stays live, so the line on its way is still this talk's.

        talk.tex: the failed re-accept never happened.  The send settles in the
        same talk, and the next read says it went; the reply calls nothing lost.
        """
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.lines.sending())
        await wire.entered()
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await _until_accept_begins(kai)
        wire.line_gate.set()
        await sending
        result = await accepting
        assert result.error
        assert "⚠" not in result.text
        assert _went("first") in (await TalkReadout.take(kai)).text()

    async def test_their_accept_during_a_failed_accept_connects_the_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex: their accept of our invite, crossing ours, still connects us.

        The failed accept never happened, so our invite was out all along and
        their accept of it completes it (DrainAcceptWhileInviting).  Its first
        line goes to them, and the reply says the talk is on.
        """
        wire = _Wire(monkeypatch)
        gate = asyncio.Event()

        async def accept_then_fail(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            msg = "relay unreachable"
            raise TimeoutError(msg)

        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        monkeypatch.setattr(TalkState, "send_accept", accept_then_fail)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await asyncio.sleep(0)
        _eric_accepts_kais_invite(kai)
        gate.set()
        result = await accepting
        assert (kai.talk.phase, kai.talk.partner_key) == (
            TalkPhase.CONNECTED,
            _ERIC_KEY,
        )
        assert wire.lines == [(_ERIC_KEY, "first")]
        assert not result.joined_nothing
        assert "they accepted your invite" in result.text
        assert "still out" not in result.text
        assert "eric" not in kai.talk.pending_invites

    @staticmethod
    async def _fail_accept_while(
        kai: CliContext,
        monkeypatch: pytest.MonkeyPatch,
        during: Callable[[], object],
        message: str = "",
    ) -> CommandResult:
        """Accept eric's invite while ours is out; *during* runs before it fails."""
        gate = asyncio.Event()

        async def accept_then_fail(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            msg = "relay unreachable"
            raise TimeoutError(msg)

        monkeypatch.setattr(TalkState, "send_accept", accept_then_fail)
        accepting = asyncio.create_task(_accept_eric(kai, message))
        await asyncio.sleep(0)
        during()
        gate.set()
        return await accepting

    @staticmethod
    def _crossed_invites(kai: CliContext) -> None:
        """Eric's invite reaches kai, who has invited eric with a first line."""
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )

    async def test_a_cut_off_first_line_after_their_accept_names_the_typed_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A cancellation while the first line goes leaves the typed line queued.

        Their accept connected the talk, so the typed line is owed to it: the
        next read sends it.  The first line, cut off, may have reached them.
        """
        wire = _Wire(monkeypatch)
        self._crossed_invites(kai)
        cut = [True]

        async def cut_off(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if cut.pop() if cut else False:
                handoff.mark()  # cut off once the line reached the connection
                raise asyncio.CancelledError
            wire.lines.append((to_key, body))

        monkeypatch.setattr(TalkState, "send_message", cut_off)
        with pytest.raises(asyncio.CancelledError):
            await self._fail_accept_while(
                kai, monkeypatch, lambda: _eric_accepts_kais_invite(kai), "typed"
            )
        text = (await TalkReadout.take(kai)).text()
        assert wire.lines == [(_ERIC_KEY, "typed")]
        assert _maybe("first") in text
        assert _went("typed") in text

    async def test_a_cut_off_accept_after_their_accept_names_the_typed_line_as_typed(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Their accept connects; ours is cut off, and the next read sends both."""
        wire = _Wire(monkeypatch)
        self._crossed_invites(kai)
        gate = asyncio.Event()

        async def cut_off(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise asyncio.CancelledError

        monkeypatch.setattr(TalkState, "send_accept", cut_off)
        accepting = asyncio.create_task(_accept_eric(kai, "typed"))
        await asyncio.sleep(0)
        _eric_accepts_kais_invite(kai)
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert wire.lines == []
        text = (await TalkReadout.take(kai)).text()
        assert wire.lines == [(_ERIC_KEY, "first"), (_ERIC_KEY, "typed")]
        assert _went("first") in text
        assert _went("typed") in text

    async def test_a_refused_first_line_after_their_accept_says_it_has_not_gone(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        self._crossed_invites(kai)

        async def refused(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            msg = "relay unreachable"
            raise TimeoutError(msg)

        monkeypatch.setattr(TalkState, "send_message", refused)
        result = await self._fail_accept_while(
            kai, monkeypatch, lambda: _eric_accepts_kais_invite(kai), "typed"
        )
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert result.error
        assert _owed("first") in result.text
        assert _owed("typed") in result.text
        assert "⚠" not in result.text
        assert _waiting(kai) == ["first", "typed"]

    async def test_their_accept_keeps_and_names_a_newer_invite(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Connecting to eric's first session leaves its other session's invite."""
        _Wire(monkeypatch)
        self._crossed_invites(kai)

        def newer_invite_then_accept() -> None:
            kai.talk.receive(
                {
                    "type": "invite",
                    "from": "eric",
                    "from_tty": "tty3",
                    "from_key": "eric:erichex3",
                    "body": "wants to talk",
                    "to_key": _KAI_KEY,
                }
            )
            kai.talk.drain_for_agent()
            _eric_accepts_kais_invite(kai)

        result = await self._fail_accept_while(
            kai, monkeypatch, newer_invite_then_accept
        )
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert kai.talk.pending_invites["eric"].session_key == "eric:erichex3"
        assert (
            "after talk_end (it withdraws your invite or ends your talk), "
            "talk eric:tty3 accepts that invite." in result.text
        )

    @staticmethod
    def _newer_invite_from_tty3(kai: CliContext) -> None:
        kai.talk.receive(
            {
                "type": "invite",
                "from": "eric",
                "from_tty": "tty3",
                "from_key": "eric:erichex3",
                "body": "wants to talk",
                "to_key": _KAI_KEY,
            }
        )
        kai.talk.drain_for_agent()

    async def test_a_failed_glare_accept_after_a_newer_invite_gives_advice_that_works(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Back to inviting, the newer invite is accepted only after talk_end."""
        _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        self._crossed_invites(kai)
        result = await self._fail_accept_while(
            kai, monkeypatch, lambda: self._newer_invite_from_tty3(kai)
        )
        assert kai.talk.phase is TalkPhase.INVITING
        assert (
            "after talk_end (it withdraws your invite or ends your talk), "
            "talk eric:tty3 accepts that invite." in result.text
        )
        await talk_commands.TalkEnding.begin(kai)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        accepted = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=kai.talk.pending_invites["eric"],
            relay_key="eric:erichex3",
            display="eric:tty3",
            resolve_tty="tty3",
            message="",
        )
        assert not accepted.error
        assert kai.talk.partner_key == "eric:erichex3"

    async def test_their_accept_queued_before_ours_and_read_meanwhile_connects(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Their accept came before ours went out, and a read drained it."""
        wire = _Wire(monkeypatch)
        self._crossed_invites(kai)
        _eric_accepts_kais_invite(kai)
        result = await self._fail_accept_while(
            kai, monkeypatch, kai.talk.drain_for_agent
        )
        assert (kai.talk.phase, kai.talk.partner_key) == (
            TalkPhase.CONNECTED,
            _ERIC_KEY,
        )
        assert wire.lines == [(_ERIC_KEY, "first")]
        assert not result.joined_nothing

    async def test_a_bug_in_the_opening_send_keeps_what_the_read_drained(
        self,
        kai: CliContext,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        kai.talk.receive(
            {
                "type": "message",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": _ERIC_KEY,
                "body": "you there?",
                "to_key": _KAI_KEY,
            }
        )
        monkeypatch.setattr(TalkState, "send_message", _broken_after_handoff)
        with caplog.at_level(logging.ERROR, logger="biff.commands.talk_read"):
            text = (await TalkReadout.take(kai)).text()
        assert "you there?" in text
        assert _maybe("first") in text
        assert LOG_HINT in text
        assert [r.exc_info is not None for r in caplog.records] == [True]

    async def test_a_line_that_could_not_be_sent_reaches_a_json_client(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """biff talk draws the fields, not the text, so the field must carry it."""
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        monkeypatch.setattr(TalkState, "send_message", _broken_after_handoff)
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["reports"] == [
            {"line": "first", "partner": "eric:tty2", "outcome": "maybe_sent"}
        ]

    async def test_an_earlier_talks_line_reaches_a_json_client(
        self, kai: CliContext
    ) -> None:
        """A report outlives its talk and names the partner it was meant for."""
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening="old"
        )
        kai.talk.reset()
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["reports"] == [
            {"line": "old", "partner": "bob:tty3", "outcome": "not_sent"}
        ]

    async def _glare_accept_refused(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> CommandResult:
        """Both invited each other; kai's accept of eric's invite is refused."""
        pending = _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        return await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message=message,
        )

    async def test_a_glare_accept_that_fails_keeps_kais_invite_out(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex: a failed accept returns to the state before it, inviting.

        Kai's invite is still out on eric's side; were kai idle, eric's accept
        of it would be dropped and eric left connected to no one.
        """
        result = await self._glare_accept_refused(kai, monkeypatch, "")
        assert result.error
        talk = kai.talk
        assert (talk.phase, talk.partner_key) == (TalkPhase.INVITING, _ERIC_KEY)
        assert _waiting(kai) == ["first"]
        assert "eric" in talk.pending_invites
        assert "may not have reached them" not in result.text
        assert "Your invite to them is still out." in result.text
        monkeypatch.setattr(TalkState, "send_message", _quiet)
        _eric_accepts_kais_invite(kai)
        await TalkReadout.take(kai)
        assert (talk.phase, talk.partner_key) == (TalkPhase.CONNECTED, _ERIC_KEY)

    async def test_an_accept_whose_line_fails_stays_connected_and_says_so(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The accept went out, so the partner is connected: keep the talk."""
        pending = _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        result = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="on my way",
        )
        assert result.error
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert _waiting(kai) == ["on my way"]
        assert _owed("on my way") in result.text

    async def test_accept_refused_when_connected_elsewhere(
        self, kai: CliContext
    ) -> None:
        """Accepting eric while connected to a different peer must not clobber it."""
        pending = _feed_invite_from_eric(kai)
        kai.talk.begin_connected(
            partner="jo", partner_tty="tty9", partner_key="jo:johex001"
        )
        result = await talk_commands.accept_invite(
            kai,
            user="eric",
            pending=pending,
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="",
        )
        assert result.error
        assert "already in a talk" in result.text.lower()
        assert kai.talk.partner_key == "jo:johex001"  # A kept
        assert "eric" in kai.talk.pending_invites  # invite not consumed


class TestSendLine:
    async def test_send_message_while_connected(self, kai: CliContext) -> None:
        """talk.tex SendMessage: a connected talk publishes the line."""
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="hello there"
        )
        assert not result.error
        lowered = result.text.lower()
        assert "sent to eric:tty2:" in lowered
        assert "hello there" in lowered

    async def test_send_confirmation_wraps_cjk_within_the_table_width(
        self, kai: CliContext
    ) -> None:
        """The echoed message must wrap, not overflow, for CJK text."""
        from biff._formatting import TABLE_WIDTH, visible_width

        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        cjk_message = "这是一段很长的中文文本用来测试自动换行是否正常工作" * 3
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message=cjk_message
        )
        assert not result.error
        lines = result.text.splitlines()
        assert len(lines) > 2  # lead + wrapped body lines
        for line in lines:
            assert visible_width(line) <= TABLE_WIDTH

    async def test_empty_message_is_a_caller_error(self, kai: CliContext) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message=""
        )
        assert result.error
        assert "provide a message" in result.text.lower()

    async def test_refuses_when_not_connected(self, kai: CliContext) -> None:
        """talk.tex SendMessage: only a connected talk sends (PY-EH-1)."""
        # Idle: never became connected to anyone.
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="hi"
        )
        assert result.error
        assert "not connected" in result.text.lower()
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_refuses_when_connected_to_a_different_partner(
        self, kai: CliContext
    ) -> None:
        kai.talk.begin_connected(
            partner="jo", partner_tty="tty9", partner_key="jo:johex001"
        )
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="hi"
        )
        assert result.error
        assert "not connected" in result.text.lower()
        assert kai.talk.partner_key == "jo:johex001"  # live partner untouched


class TestEndOrCancel:
    async def test_no_active_session(self, kai: CliContext) -> None:
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert "no active talk session" in result.text.lower()
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_end_while_inviting_returns_to_idle(self, kai: CliContext) -> None:
        kai.talk.begin_invite(partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY)
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert not result.error
        assert "eric" in result.text
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_end_while_inviting_reports_the_queued_line_not_sent(
        self, kai: CliContext
    ) -> None:
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert _waiting(kai) == []
        assert _not_sent("hi") in ended.text

    async def test_end_while_connected_returns_to_idle(self, kai: CliContext) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert "talk session with eric ended" in result.text.lower()
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_double_end_is_no_op(self, kai: CliContext) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        second = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert "no active talk session" in second.text.lower()


class TestTalkDispatcher:
    async def test_offline_user_reports_not_online(self, kai: CliContext) -> None:
        result = await talk_commands.talk(kai, "@ghost", "")
        assert result.error
        assert "not online" in result.text.lower()
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_idle_dispatch_starts_invite(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        result = await talk_commands.talk(kai, "@eric:tty2", "")
        assert not result.error
        assert kai.talk.phase is TalkPhase.INVITING
        assert kai.talk.partner_key == _ERIC_KEY

    async def test_pending_invite_dispatch_accepts(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        result = await talk_commands.talk(kai, "@eric", "")
        assert not result.error
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert kai.talk.pending_invites == {}

    async def test_a_failed_glare_accept_joins_nothing(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Kai's invite belongs to the call that sent it, not to this accept.

        The accept connected nothing, so its caller must not wait on, or
        withdraw, the invite another terminal on this session is waiting on.
        """
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await talk_commands.talk(kai, "@eric:tty2", "")
        assert result.error
        assert "Could not reach eric:tty2 — accept not sent" in result.text
        assert not result.joined
        assert kai.talk.phase is TalkPhase.INVITING

    async def test_connected_dispatch_sends_message(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "@eric:tty2", "ping")
        assert not result.error
        assert "sent to" in result.text.lower()
        assert kai.talk.phase is TalkPhase.CONNECTED

    async def test_a_line_in_the_live_talk_is_sent(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "@eric:tty2", "ping", line=True)
        assert not result.error
        assert result.joined

    async def test_a_line_whose_talk_ended_invites_no_one(
        self, kai: CliContext
    ) -> None:
        """A read took the hangup: the line typed after it is not an invite."""
        await _register_eric(kai.relay)
        result = await talk_commands.talk(kai, "@eric:tty2", "hi", line=True)
        assert result.error
        assert not result.joined
        assert "ended" in result.text
        assert kai.talk.phase is TalkPhase.IDLE

    async def test_a_line_never_accepts_a_waiting_invite(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        result = await talk_commands.talk(kai, "@eric", "hi", line=True)
        assert result.error
        assert kai.talk.phase is TalkPhase.IDLE
        assert "eric" in kai.talk.pending_invites

    async def test_a_line_goes_to_the_live_partner_without_their_presence(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No presence row for eric: the live talk, not a lookup, takes the line."""
        sent: list[tuple[str, str]] = []

        async def recorded(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            sent.append((to_key, body))

        monkeypatch.setattr(TalkState, "send_message", recorded)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "eric:tty2", "ping", line=True)
        assert not result.error, result.text
        assert sent == [(_ERIC_KEY, "ping")]
        assert kai.talk.phase is TalkPhase.CONNECTED

    async def test_a_line_to_the_partner_never_accepts_their_pending_invite(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        sent: list[tuple[str, str]] = []

        async def recorded(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            sent.append((to_key, body))

        async def no_accept(_talk: TalkState, *, to_key: str, handoff: Handoff) -> None:
            pytest.fail(f"a typed line sent an accept to {to_key}")

        monkeypatch.setattr(TalkState, "send_message", recorded)
        monkeypatch.setattr(TalkState, "send_accept", no_accept)
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "eric:tty2", "ping", line=True)
        assert not result.error, result.text
        assert sent == [(_ERIC_KEY, "ping")]

    async def test_a_line_to_someone_else_is_refused_and_keeps_the_talk(
        self, kai: CliContext
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "dana:tty3", "ping", line=True)
        assert result.error
        assert "dana:tty3" in result.text
        assert "not sent" in result.text
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert kai.talk.partner_key == _ERIC_KEY


class TestALineTheEndDropped:
    """A first line never sent when the talk ends is named, once."""

    _NOT_SENT = "⚠ Your line to eric:tty2 was not sent"

    async def test_a_hangup_before_the_read_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex DrainEnd: eric hangs up while kai's line is still owed."""
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi bob"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()  # the relay is down: the line waits
        kai.talk.receive(
            {
                "type": "end",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": _ERIC_KEY,
                "body": "",
                "to_key": _KAI_KEY,
            }
        )
        text = (await TalkReadout.take(kai)).text()
        assert f"{self._NOT_SENT}: hi bob" in text
        assert self._NOT_SENT not in (await TalkReadout.take(kai)).text()

    async def test_talk_end_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex CancelInvite: the reply names the line; no read repeats it."""
        _Wire(monkeypatch)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi bob"
        )
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert _not_sent("hi bob") in result.text
        assert self._NOT_SENT not in (await TalkReadout.take(kai)).text()

    async def test_a_failed_invite_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_invite", _unreachable)
        result = await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="hi bob",
        )
        assert result.error
        assert _not_sent("hi bob") in result.text
        assert self._NOT_SENT not in (await TalkReadout.take(kai)).text()

    async def test_a_failed_accept_reports_its_line_once(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex RespondToInviteWhileInviting: the line stays queued, not lost.

        The failed accept never happened, so kai's invite keeps its line for
        eric's accept; neither the reply nor a read calls it lost.
        """
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert _on_accept("first") in result.text
        assert "⚠" not in result.text
        assert "⚠" not in (await TalkReadout.take(kai)).text()
        assert _waiting(kai) == ["first"]


async def test_a_read_shows_one_note_for_a_line_not_there_yet(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owed after a refused send: one waiting note, and no warning."""
    monkeypatch.setattr(TalkState, "send_message", _unreachable)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
    )
    _eric_accepts_kais_invite(kai)
    lines = (await TalkReadout.take(kai)).text().split("\n")
    assert lines.count(_owed("hi")) == 1
    assert not [line for line in lines if line.startswith("⚠")]


class TestEveryFirstLineIsAccounted:
    """Every line is sent, still owed, or named once; none just vanishes."""

    @staticmethod
    def _invite_eric(kai: CliContext, line: str) -> None:
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening=line
        )

    @staticmethod
    def _frame(kind: str, body: str = "") -> dict[str, str]:
        return {
            "type": kind,
            "from": "eric",
            "from_tty": "tty2",
            "from_key": _ERIC_KEY,
            "body": body,
            "to_key": _KAI_KEY,
        }

    async def test_a_glare_accept_that_fails_keeps_both_lines_for_their_accept(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both invited; kai answers with its own line and the accept is refused.

        Kai's invite is out again (talk.tex), and its queue keeps both lines,
        the invite's first: they go when eric accepts.  Nothing is lost.
        """
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "second")
        assert _on_accept("first") in result.text
        assert _on_accept("second") in result.text
        assert "⚠" not in result.text
        assert kai.talk.phase is TalkPhase.INVITING
        assert _waiting(kai) == ["first", "second"]

    async def test_a_glare_accept_overtaken_by_the_end_names_both_lines(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        accepting = asyncio.create_task(_accept_eric(kai, "second"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        accepted = await accepting
        assert _not_sent("first") in end.text
        assert _not_sent("second") in end.text
        assert accepted.error
        assert "has since ended" in accepted.text
        assert wire.lines == []

    async def test_an_accept_cancelled_while_publishing_rolls_back(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No phantom CONNECTED: the invite comes back and the line is named.

        The line goes only after the accept, so it never left.
        """
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "hi")
        assert kai.talk.phase is TalkPhase.IDLE
        assert "eric" in kai.talk.pending_invites
        assert wire.lines == []
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hi") in text
        assert _maybe("hi") not in text

    async def test_an_accept_line_cancelled_while_sending_is_named(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both invited; the accept carries the invite's line and is cut off."""
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_message", _cut_off_after_handoff)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "")
        text = (await TalkReadout.take(kai)).text()
        assert _maybe("first") in text

    async def test_talk_end_names_a_line_still_on_its_way(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The end says the line was on its way; the next read says it went."""
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        self._invite_eric(kai, "first")
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.lines.sending())
        await wire.entered()
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.line_gate.set()
        await sending
        assert (
            "Your line to eric:tty2 was on its way as the talk ended; "
            "talk_read reports what became of it: first"
        ) in result.text
        assert _went("first") in (await TalkReadout.take(kai)).text()

    @pytest.mark.parametrize("fails", [False, True])
    async def test_a_late_outcome_is_named_with_its_own_partner(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, *, fails: bool
    ) -> None:
        """A line that settles after its talk ended is named with eric, not bob.

        A refusal after the end is final: the closed queue reports it not sent.
        """
        gate, entered = asyncio.Event(), asyncio.Event()

        async def slow(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            del to_key, body
            entered.set()
            await gate.wait()
            if fails:
                raise TimeoutError

        monkeypatch.setattr(TalkState, "send_message", slow)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        self._invite_eric(kai, "first")
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.lines.sending())
        await asyncio.wait_for(entered.wait(), 5)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        await sending
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        text = (await TalkReadout.take(kai)).text()
        assert (_not_sent("first") if fails else _went("first")) in text
        assert "bob" not in text

    async def test_an_accept_that_outlives_its_talk_tells_them_it_ended(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The end frame went before the accept, so eric would think it is live."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        frames: list[str] = []

        async def send_end(_state: TalkState, *, to_key: str) -> None:
            frames.append(f"end {to_key} after {len(wire.accepts)} accepts")

        monkeypatch.setattr(TalkState, "send_end", send_end)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        await accepting
        assert frames[-1] == f"end {_ERIC_KEY} after 1 accepts"

    async def test_a_bug_in_the_owed_accept_keeps_what_the_read_drained(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        kai.talk.receive(self._frame("message", "are you there"))
        monkeypatch.setattr(TalkReadout, "publish_owed_accept", _broken)
        assert "are you there" in (await TalkReadout.take(kai)).text()

    async def test_a_line_that_went_before_the_end_is_named_by_the_end(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex LocalEnd: no read saw it go, so the end says so, once."""
        wire = _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        self._invite_eric(kai, "secret for eric")
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()  # the accept arrived: the feed sent it
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="priya",
            partner_tty="tty3",
            partner_key="priya:priyahex",
            opening="",
        )
        assert wire.lines == [(_ERIC_KEY, "secret for eric")]
        assert _went("secret for eric") in end.text
        assert "secret for eric" not in (await TalkReadout.take(kai)).text()

    async def test_a_refused_accept_leaves_a_line_that_already_went_to_the_read(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An accept reply names its own lines; the read names the rest, once."""
        _Wire(monkeypatch)
        self._invite_eric(kai, "first")
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert "first" not in result.text
        text = (await TalkReadout.take(kai)).text()
        assert text.count(_went("first")) == 1
        assert "first" not in (await TalkReadout.take(kai)).text()

    async def test_a_long_line_typed_again_on_the_accept_is_not_called_unsent(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        long = "y" * (MAX_BODY_LEN + 10)
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, long)
        result = await _accept_eric(kai, long)
        assert "was not sent" not in result.text
        assert len(wire.lines) == 1

    async def test_a_glare_accept_names_only_its_own_lines(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An older report may have arrived: the next read words it, not the accept."""
        _Wire(monkeypatch)
        kai.talk.begin_invite(
            partner="bob",
            partner_tty="tty3",
            partner_key="bob:bobhex01",
            opening="older",
        )
        kai.talk.reset()
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        result = await _accept_eric(kai, "second")
        assert _went("first") in result.text
        assert _went("second") in result.text
        assert "older" not in result.text
        older = "⚠ Your line to bob:tty3 was not sent: older"
        assert older in (await TalkReadout.take(kai)).text()

    async def test_a_refused_accept_after_a_new_invite_keeps_that_invite(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The talk ended and kai invited bob: the refusal must not undo bob's."""
        gate = asyncio.Event()

        async def refused_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening="hi"
        )
        gate.set()
        await accepting
        assert kai.talk.phase is TalkPhase.INVITING
        assert _waiting(kai) == ["hi"]

    async def test_a_refused_accept_never_claims_a_later_talks_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """bob's line went in bob's talk: eric's refusal must not word it."""
        wire = _Wire(monkeypatch)
        gate = asyncio.Event()

        async def refused_later(
            _state: TalkState, *, to_key: str, handoff: Handoff
        ) -> None:
            await gate.wait()
            wire.order.append(("refused accept", to_key, ""))
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await _until_accept_begins(kai)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="bob",
            partner_tty="tty3",
            partner_key="bob:bobhex01",
            opening="hi bob",
        )
        kai.talk.receive(
            {
                **self._frame("accept"),
                "from": "bob",
                "from_tty": "tty3",
                "from_key": "bob:bobhex01",
            }
        )
        # bob's line waits for eric's accept: one frame is in flight at a time.
        sending = asyncio.create_task(kai.talk.lines.sending())
        gate.set()
        refused = await accepting
        await sending
        assert wire.order == [
            ("refused accept", _ERIC_KEY, ""),
            ("message", "bob:bobhex01", "hi bob"),
        ]
        assert "hi bob" not in refused.text
        assert "hi bob" in (await TalkReadout.take(kai)).text()

    async def test_an_outlived_accept_leaves_a_new_talk_with_them_alone(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """kai invited eric again: a second end frame would end that invite."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        ends: list[str] = []

        async def send_end(_state: TalkState, *, to_key: str) -> None:
            ends.append(to_key)

        monkeypatch.setattr(TalkState, "send_end", send_end)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, ""))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        self._invite_eric(kai, "again")
        wire.accept_gate.set()
        result = await accepting
        assert ends == [_ERIC_KEY]  # the end's own frame only
        assert result.text == "Accepted eric:tty2, but the talk has since ended."

    async def test_a_cancel_while_freeing_them_leaves_the_line_to_the_end(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The end closed the queue and named the line; the cut-off accept cannot."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        ends: list[str] = []

        async def send_end(_state: TalkState, *, to_key: str) -> None:
            ends.append(to_key)
            if len(ends) > 1:  # the second frame, the one that frees eric
                raise asyncio.CancelledError

        monkeypatch.setattr(TalkState, "send_end", send_end)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "hi"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert _not_sent("hi") in end.text
        assert "hi" not in (await TalkReadout.take(kai)).text()


class TestAnEarlierTalksLine:
    """A line an earlier talk left unreported is named once, with its partner.

    Each line here is an accept's own, cut off before the accept went, so it
    never left: it is named as not sent, never as one that may have reached.
    """

    _MAYBE = "may not have been sent"

    @staticmethod
    async def _cut_off_accept(kai: CliContext, monkeypatch: pytest.MonkeyPatch) -> None:
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "old")
        kai.talk.consume_pending_invite("eric")

    @staticmethod
    async def _invite_eric(kai: CliContext, line: str) -> CommandResult:
        return await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message=line,
        )

    async def test_the_next_invite_names_it_and_the_new_talk_never_does(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._cut_off_accept(kai, monkeypatch)
        monkeypatch.setattr(TalkState, "send_invite", _quiet)
        invited = await self._invite_eric(kai, "new")
        assert _not_sent("old") in invited.text
        assert self._MAYBE not in invited.text
        assert "old" not in (await TalkReadout.take(kai)).text()

    async def test_a_failed_invite_names_it_apart_from_its_own_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._cut_off_accept(kai, monkeypatch)
        monkeypatch.setattr(TalkState, "send_invite", _unreachable)
        invited = await self._invite_eric(kai, "new")
        assert _not_sent("old") in invited.text
        assert _not_sent("new") in invited.text
        assert self._MAYBE not in invited.text

    async def test_an_accept_cut_off_after_a_new_invite_leaves_its_line_to_the_end(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "old"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        accepting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert _not_sent("old") in end.text
        assert "old" not in (await TalkReadout.take(kai)).text()

    async def test_a_read_takes_an_earlier_held_line_and_names_it_once(
        self, kai: CliContext
    ) -> None:
        self_talk = kai.talk
        self_talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="old"
        )
        self_talk.reset()  # the talk ended with the line still queued
        self_talk.begin_invite(  # a new talk began before any read
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("old") in text
        assert self._MAYBE not in text
        assert "old" not in (await TalkReadout.take(kai)).text()


class TestEveryCutOffLineIsNamed:
    """Every line a cancellation or a refusal leaves is named, with its partner."""

    @staticmethod
    def _glare(kai: CliContext, held: str) -> None:
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening=held
        )

    @staticmethod
    def _invite_bob(kai: CliContext) -> None:
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )

    async def test_a_refused_accept_leaves_a_later_talks_reports_alone(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate = asyncio.Event()

        async def refused_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise TimeoutError

        monkeypatch.setattr(TalkState, "send_accept", refused_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "old"))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        self._invite_bob(kai)
        kai.talk.lines.reports.record(  # bob's talk's own report
            Outgoing("later", "bob:tty3", "bob:bobhex01"), "maybe_sent"
        )
        gate.set()
        result = await accepting
        assert "later" not in result.text
        assert "later" in (await TalkReadout.take(kai)).text()

    async def test_a_cut_off_glare_line_leaves_the_accepts_line_for_the_read(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The invite's line is cut off; the accept's own line waits, then goes."""
        wire = _Wire(monkeypatch)
        cut = [True]

        async def cut_once(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if cut and cut.pop():
                handoff.mark()  # cut off once the line reached the connection
                raise asyncio.CancelledError
            wire.lines.append((to_key, body))

        monkeypatch.setattr(TalkState, "send_message", cut_once)
        self._glare(kai, "held")
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "mine")
        text = (await TalkReadout.take(kai)).text()
        assert _maybe("held") in text  # its send was cut off
        assert _went("mine") in text
        assert wire.lines == [(_ERIC_KEY, "mine")]

    async def test_an_accept_line_cut_off_after_its_talk_ended_is_earlier(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "old"))
        await wire.entered()
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        self._invite_bob(kai)
        accepting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert "was on its way as the talk ended" in end.text
        assert _maybe("old") in (await TalkReadout.take(kai)).text()

    async def test_an_outlived_accept_cut_off_leaves_both_lines_to_the_end(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        self._glare(kai, "held")
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "mine"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        monkeypatch.setattr(TalkState, "send_end", _cancelled)
        wire.accept_gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert _not_sent("held") in end.text  # neither line ever left
        assert _not_sent("mine") in end.text
        text = (await TalkReadout.take(kai)).text()
        assert "held" not in text
        assert "mine" not in text

    async def test_the_next_invite_names_every_earlier_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        self._glare(kai, "held")
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "mine")
        kai.talk.consume_pending_invite("eric")
        monkeypatch.setattr(TalkState, "send_invite", _quiet)
        invited = await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="new",
        )
        assert _not_sent("held") in invited.text  # neither line ever left
        assert _not_sent("mine") in invited.text


class TestAReAcceptWhileConnected:
    """A re-accept's line is an ordinary line, not a first line."""

    async def test_a_refused_re_accept_still_sends_its_line_in_the_live_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "an ordinary line")
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert "first line" not in result.text
        assert _went("an ordinary line") in result.text


async def test_an_accept_line_the_same_as_the_first_line_in_flight_goes_once(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The accept repeating our invite's first line, already in flight, adds none.

    Whether the first line still waits or is already on its way is timing, so
    it decides nothing: the line goes once, and is named once.
    """
    wire = _Wire(monkeypatch)
    wire.line_gate = asyncio.Event()
    _feed_invite_from_eric(kai)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="same"
    )
    _eric_accepts_kais_invite(kai)
    sending = asyncio.create_task(kai.talk.lines.sending())
    await wire.entered()
    monkeypatch.setattr(TalkState, "send_accept", _unreachable)
    accepting = asyncio.create_task(_accept_eric(kai, "same"))
    await _until_accept_begins(kai)
    wire.line_gate.set()
    await sending
    result = await accepting
    later = (await TalkReadout.take(kai)).text()
    assert wire.lines == [(_ERIC_KEY, "same")]
    assert (result.text + later).count(_went("same")) == 1


async def _quiet(*_args: object, **_kwargs: object) -> None:
    """A publish that succeeds and records nothing."""


async def _cancelled(*_args: object, **_kwargs: object) -> None:
    raise asyncio.CancelledError


class TestNoLineVanishes:
    """Every line the user typed is named once, whatever cuts its talk short."""

    async def test_a_sent_line_is_named_with_its_partner_when_a_new_talk_starts(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()  # the feed sends kai's first line
        assert wire.lines == [(_ERIC_KEY, "hi")]
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "yo")
        invited = await talk_commands.invite(
            kai,
            user="bob",
            relay_key="bob:bobhex01",
            display="bob:tty3",
            resolve_tty="tty3",
            message="",
        )
        assert _went("hi") in invited.text
        assert _not_sent("yo") in invited.text  # the new talk closed eric's queue
        assert invited.notes == (_went("hi"), _not_sent("yo"))

    async def test_a_cancelled_re_accept_leaves_its_line_for_the_live_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "an ordinary line")
        text = (await TalkReadout.take(kai)).text()
        assert wire.lines == [(_ERIC_KEY, "an ordinary line")]
        assert _went("an ordinary line") in text

    async def test_a_re_accept_whose_line_is_cut_off_names_it(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_message", _cut_off_after_handoff)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "an ordinary line")
        text = (await TalkReadout.take(kai)).text()
        assert _maybe("an ordinary line") in text

    async def test_a_refused_re_accept_after_the_end_says_the_talk_ended(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate = asyncio.Event()

        async def refused_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise TimeoutError

        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", refused_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "line"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        result = await accepting
        assert kai.talk.phase is TalkPhase.IDLE
        assert "still connected" not in result.text
        assert "the talk has ended" in result.text
        assert _not_sent("line") in end.text  # the end closed the queue
        assert result.notes == ()

    async def test_an_end_carries_its_notes_as_a_list(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert ended.json_data == {"notes": [_not_sent("hello")]}


class TestEveryLineReachesSomeone:
    """A report a reply or read takes is shown; one nobody takes stays for a read."""

    async def test_a_hangup_for_a_departed_client_keeps_the_line_for_the_next(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        await talk_commands.end_talk(kai)
        assert kai.talk.phase is TalkPhase.IDLE
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hello") in text

    async def test_an_end_cut_off_mid_publish_keeps_the_line_for_a_read(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_withdraw", _cancelled)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        with pytest.raises(asyncio.CancelledError):
            (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hello") in text

    async def test_a_line_cut_off_in_a_live_talk_is_named_by_the_next_read(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        monkeypatch.setattr(TalkState, "send_message", _cut_off_after_handoff)
        with pytest.raises(asyncio.CancelledError):
            await talk_commands.send_line(
                kai, to_key=_ERIC_KEY, display="eric:tty2", message="typed line"
            )
        text = (await TalkReadout.take(kai)).text()
        assert _maybe("typed line") in text

    async def test_an_unsent_line_is_named_by_the_end_never_in_the_next_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        monkeypatch.setattr(TalkState, "send_invite", _quiet)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "for eric")
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert _not_sent("for eric") in ended.text  # the accept never went
        await talk_commands.invite(
            kai,
            user="bob",
            relay_key="bob:bobhex01",
            display="bob:tty3",
            resolve_tty="tty3",
            message="",
        )
        assert "for eric" not in (await TalkReadout.take(kai)).text()

    async def test_a_line_left_when_a_new_talk_starts_is_reported_with_its_partner(
        self, kai: CliContext
    ) -> None:
        state = kai.talk
        state.begin_connected(partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY)
        state.queue_line("for eric")
        state.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        assert state.lines.reports.take() == (
            LineReport(line="for eric", partner="eric:tty2", outcome="not_sent"),
        )

    @pytest.mark.parametrize("message", ["first", ""], ids=["accept", "re-accept"])
    async def test_a_line_refused_after_the_talk_ended_is_not_sent_again(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> None:
        gate = asyncio.Event()

        async def refused_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise TimeoutError

        re_accept = not message
        line = "line" if re_accept else message
        if re_accept:
            kai.talk.begin_connected(
                partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
            )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_message", refused_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, line))
        for _ in range(3):
            await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        result = await accepting
        assert kai.talk.phase is TalkPhase.IDLE
        assert "send it again" not in result.text
        assert "Connected to" not in result.text
        assert "the talk has since ended" in result.text
        assert result.text.count(f": {line}") == 1
        assert _not_sent(line) in result.text  # the relay refused it: it never left
        assert "may not have been sent" not in result.text

    async def test_an_outlived_re_accept_names_its_line_once(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate = asyncio.Event()

        async def accept_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()

        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", accept_later)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "late line"))
        await asyncio.sleep(0)
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        result = await accepting
        assert "has since ended" in result.text
        assert end.text.count(_not_sent("late line")) == 1
        assert "late line" not in result.text

    async def test_a_read_carries_every_report_on_the_wire(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_message", _quiet)
        talk = kai.talk
        talk.begin_connected(partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY)
        talk.queue_line("went")
        await talk.send_queued()
        talk.queue_line("typed")
        talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["reports"] == [
            {"line": "went", "partner": "eric:tty2", "outcome": "sent"},
            {"line": "typed", "partner": "eric:tty2", "outcome": "not_sent"},
        ]


class TestAnEndTakesItsReportsAfterItsLastWait:
    """An end cut off after it told the partner leaves its reports for a read."""

    async def test_a_daemon_end_cut_off_while_it_stamps_activity_keeps_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        monkeypatch.setattr(talk_methods, "update_current_session", _cancelled)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        with pytest.raises(asyncio.CancelledError):
            await TalkMethods.talk_end(kai, Params("talk_end", {}))
        assert kai.talk.phase is TalkPhase.IDLE
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hello") in text

    async def test_an_mcp_end_whose_refresh_is_cut_off_still_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tools = _mcp_tools(kai, monkeypatch)
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        text = await tools["talk_end"]()
        assert kai.talk.phase is TalkPhase.IDLE
        assert _not_sent("hello") in text

    @pytest.mark.parametrize("connected", [False, True])
    async def test_a_hangup_for_a_client_that_left_leaves_the_line_for_the_next(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, connected: bool
    ) -> None:
        """biffd ends a talk its last client left; the next client's read names it."""
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        if connected:  # eric accepted; the line was not sent before the hangup
            _eric_accepts_kais_invite(kai)
            kai.talk.drain_for_agent()
            assert kai.talk.phase is TalkPhase.CONNECTED
        await TalkChannel.hang_up(kai)
        assert kai.talk.phase is TalkPhase.IDLE
        text = (await TalkReadout.take(kai)).text()
        assert "hello" in text

    @pytest.mark.parametrize("tool", ["talk_read", "talk_listen"])
    async def test_an_mcp_read_whose_refresh_is_cut_off_still_replies(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, tool: str
    ) -> None:
        """What a read drained reaches its reply, whatever the refresh does."""
        tools = _mcp_tools(kai, monkeypatch)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        kai.talk.receive(
            {
                "type": "message",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": _ERIC_KEY,
                "body": "you there?",
                "to_key": _KAI_KEY,
            }
        )
        kai.talk.lines.reports.record(
            Outgoing("typed line", "eric:tty2", _ERIC_KEY), "maybe_sent"
        )
        kai.talk.lines.reports.record(
            Outgoing("first line", "bob:tty3", "bob:bobhex01"), "not_sent"
        )
        text = await (tools[tool](0) if tool == "talk_listen" else tools[tool]())
        assert "you there?" in text
        assert "typed line" in text
        assert "first line" in text

    async def test_an_mcp_talk_whose_refresh_is_cut_off_still_names_its_notes(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The command took its notes into the reply; the refresh cannot lose them."""
        tools = _mcp_tools(kai, monkeypatch)

        async def invited(_ctx: object, _to: str, _message: str) -> CommandResult:
            return CommandResult(text="Invite sent to eric:tty2. old line")

        monkeypatch.setattr(talk_commands, "talk", invited)
        text = await tools["talk"]("@eric:tty2", "hi")
        assert text == "Invite sent to eric:tty2. old line"


def _mcp_tools(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Callable[..., Awaitable[str]]]:
    """Register the MCP talk tools over *kai*'s talk; every refresh is cut off."""
    tools: dict[str, Callable[..., Awaitable[str]]] = {}

    class _Tools:
        @staticmethod
        def tool(
            **named: object,
        ) -> Callable[[Callable[..., Awaitable[str]]], Callable[..., Awaitable[str]]]:
            def keep(
                fn: Callable[..., Awaitable[str]],
            ) -> Callable[..., Awaitable[str]]:
                tools[str(named["name"])] = fn
                return fn

            return keep

    state = MagicMock()
    state.checkout_off = False
    state.talk = kai.talk
    monkeypatch.setattr(mcp_talk, "NatsRelay", MagicMock)
    monkeypatch.setattr(mcp_talk, "update_current_session", _quiet)
    monkeypatch.setattr(mcp_talk, "refresh_talk", _cancelled)
    mcp_talk.register(cast("FastMCP[ServerState]", _Tools()), state)
    return tools


class TestJoinedIsTheSessionsStandingAfterTheCall:
    """``joined`` says the session is in the addressed talk as the reply leaves."""

    async def test_a_refused_line_joined_the_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _register_eric(kai.relay)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        result = await talk_commands.talk(kai, "@eric:tty2", "hi")
        assert result.error
        assert result.joined

    async def test_an_empty_line_joined_the_talk(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        result = await talk_commands.talk(kai, "@eric:tty2", "")
        assert result.error
        assert result.joined

    async def test_a_talk_to_someone_else_did_not_join(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        kai.talk.begin_connected(
            partner="alice", partner_tty="tty1", partner_key="alice:alicehex"
        )
        result = await talk_commands.talk(kai, "@eric:tty2", "hi")
        assert result.error
        assert "already in a talk" in result.text.lower()
        assert not result.joined
        assert kai.talk.partner_key == "alice:alicehex"  # live talk untouched

    async def test_an_accept_whose_line_failed_joined_the_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        result = await talk_commands.talk(kai, "@eric", "hi")
        assert result.error
        assert result.joined

    async def test_a_refused_reinvite_of_the_same_peer_did_not_join(
        self, kai: CliContext
    ) -> None:
        """Another terminal's invite to eric is out: the refusal must not enter it."""
        await _register_eric(kai.relay)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening=""
        )
        result = await talk_commands.talk(kai, "@eric:tty2", "second")
        assert result.error
        assert not result.joined
        assert kai.talk.phase is TalkPhase.INVITING

    async def test_an_invite_joined_the_talk_it_opened(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        result = await talk_commands.talk(kai, "@eric:tty2", "")
        assert not result.error
        assert result.joined

    async def test_an_accept_whose_talk_ended_during_its_line_did_not_join(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)

        async def end_meanwhile(
            _state: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            del to_key, body
            kai.talk.receive(
                {
                    "type": "end",
                    "from": "eric",
                    "from_tty": "tty2",
                    "from_key": _ERIC_KEY,
                    "body": "",
                    "to_key": _KAI_KEY,
                }
            )
            kai.talk.drain_for_agent()  # a read running meanwhile takes the end

        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_message", end_meanwhile)
        result = await talk_commands.talk(kai, "@eric", "hello")
        assert kai.talk.phase is TalkPhase.IDLE
        assert not result.joined


class TestTypedLineAfterAHeldFirstLine:
    """A line the relay refused goes before anything typed after it."""

    @staticmethod
    def _wire(monkeypatch: pytest.MonkeyPatch, *, refusing: bool) -> list[str]:
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if refusing:
                raise TimeoutError(to_key)
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        return sent

    async def _refused_first_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._wire(monkeypatch, refusing=True)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        await TalkReadout.take(kai)  # the relay refuses: the line waits

    async def test_the_held_first_line_goes_before_the_typed_one(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._refused_first_line(kai, monkeypatch)
        sent = self._wire(monkeypatch, refusing=False)
        await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        assert sent == ["first", "second"]
        assert _went("first") in (await TalkReadout.take(kai)).text()

    async def test_a_typed_line_waits_while_the_first_line_cannot_go(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._refused_first_line(kai, monkeypatch)
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        assert result.error
        assert "your line waits" in result.text
        assert "do not send it again" in result.text
        assert _waiting(kai) == ["first", "second"]

    async def test_a_typed_line_waits_for_the_line_on_its_way_then_follows_it(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The send in flight is refused, goes again first, and is typed once."""
        gate = asyncio.Event()
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if body == "first" and not gate.is_set():
                await gate.wait()
                raise TimeoutError(to_key)
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        reading = asyncio.create_task(TalkReadout.take(kai))
        await _until_in_flight(kai)
        typing = asyncio.create_task(
            talk_commands.send_line(
                kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
            )
        )
        for _ in range(20):  # every chance to overtake the line in flight
            await asyncio.sleep(0)
        assert sent == []  # the typed line waits for the line in flight
        gate.set()
        await reading
        typed = await typing
        assert not typed.error
        assert sent == ["first", "second"]

    @pytest.mark.parametrize("reconnected", [False, True])
    async def test_a_typed_line_is_not_sent_once_the_talk_ends(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, *, reconnected: bool
    ) -> None:
        """The talk ends while its first line is sent: the typed line stays home.

        A new talk with the same partner is not the talk it was typed into.
        """
        gate = asyncio.Event()
        sent: list[str] = []

        async def wire(
            _talk: TalkState, *, to_key: str, body: str, handoff: Handoff
        ) -> None:
            if body == "first":
                await gate.wait()
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        kai.talk.drain_for_agent()
        typing = asyncio.create_task(
            talk_commands.send_line(
                kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
            )
        )
        await _until_in_flight(kai)
        kai.talk.reset()  # a talk_end from another call
        if reconnected:
            kai.talk.begin_invite(
                partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening=""
            )
            _eric_accepts_kais_invite(kai)
            kai.talk.drain_for_agent()
            assert kai.talk.phase is TalkPhase.CONNECTED
        gate.set()
        result = await typing
        assert "second" not in sent
        assert result.error
        assert "ended" in result.text
        assert "not sent" in result.text


class TestAHeldLineIsNotSentNotLost:
    """A line queued while inviting never left, so no report says it may have."""

    async def test_talk_end_while_inviting_says_withdrawn_and_not_sent(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        await _register_eric(kai.relay)
        invited = await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="first",
        )
        assert not invited.error
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert "was not sent: first" in ended.text
        assert "may not have reached them: first" not in ended.text
        assert "Invite to eric:tty2 withdrawn." in ended.text
        assert wire.lines == []

    async def test_a_withdraw_that_cannot_reach_them_names_their_session(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_end", _unreachable)
        await _register_eric(kai.relay)
        await talk_commands.invite(
            kai,
            user="eric",
            relay_key=_ERIC_KEY,
            display="eric:tty2",
            resolve_tty="tty2",
            message="first",
        )
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert ended.error
        assert "Talk invite to eric:tty2 withdrawn locally" in ended.text
        assert "was not sent: first" in ended.text

    async def test_a_read_after_the_partners_hangup_says_not_sent(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.lines.sending()  # the relay refuses: the line waits
        kai.talk.receive(
            {
                "type": "end",
                "from": "eric",
                "from_tty": "tty2",
                "from_key": _ERIC_KEY,
                "body": "",
                "to_key": _KAI_KEY,
            }
        )
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hi") in text
        assert _maybe("hi") not in text

    async def test_a_line_cut_off_mid_publish_may_not_have_reached_them(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()  # never set: the publish hangs
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="cut"
        )
        _eric_accepts_kais_invite(kai)
        publishing = asyncio.create_task(kai.talk.lines.sending())
        await wire.entered()
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        publishing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await publishing
        assert "was on its way as the talk ended" in ended.text
        assert "was not sent: cut" not in ended.text
        assert _maybe("cut") in (await TalkReadout.take(kai)).text()

    async def test_an_accept_cut_off_after_its_talk_ended_says_not_sent(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        gate = asyncio.Event()

        async def cut_off_later(*_args: object, **_kwargs: object) -> None:
            await gate.wait()
            raise asyncio.CancelledError

        monkeypatch.setattr(TalkState, "send_accept", cut_off_later)
        accepting = asyncio.create_task(_accept_eric(kai, "hello"))
        await asyncio.sleep(0)
        assert kai.talk.phase is TalkPhase.CONNECTED
        kai.talk.reset()  # the talk ends while the accept is in flight
        gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        text = (await TalkReadout.take(kai)).text()
        assert _not_sent("hello") in text
        assert _maybe("hello") not in text


_ERIC_B_KEY = "eric:erichex2"
_ZED_KEY = "zed:zedhex01"  # above kai's key, so kai answers zed's glare


def _invite_frame(user: str, tty: str, key: str) -> dict[str, str]:
    return {
        "type": "invite",
        "from": user,
        "from_tty": tty,
        "from_key": key,
        "body": "wants to talk",
        "to_key": _KAI_KEY,
    }


class TestAnInviteAnsweredIsTheSessionsOwn:
    """talk.tex ``RespondToInviteWhileInviting`` and ``…WhileConnected``.

    An invite is answered only when it comes from the very session of the talk:
    ``pendingInvites target? = partnerKey``.  Another session of the same user
    has its own invite, which stays pending.
    """

    @pytest.fixture()
    async def two_erics(self, relay: LocalRelay) -> None:
        await _register_eric(relay)
        await relay.update_session(
            UserSession(user="eric", tty="erichex2", tty_name="tty3", repo="test")
        )

    @pytest.mark.usefixtures("two_erics")
    async def test_inviting_one_session_does_not_answer_anothers_invite(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        await talk_commands.talk(kai, "eric:tty2", "")
        kai.talk.receive(_invite_frame("eric", "tty3", _ERIC_B_KEY))
        kai.talk.drain_for_agent()
        result = await talk_commands.talk(kai, "eric:tty2", "")
        assert result.error
        assert "Already in a talk with eric:tty2" in result.text
        assert (kai.talk.phase, kai.talk.partner_key) == (
            TalkPhase.INVITING,
            _ERIC_KEY,
        )
        assert kai.talk.pending_invites["eric"].session_key == _ERIC_B_KEY
        assert wire.accepts == []

    @pytest.mark.usefixtures("two_erics")
    async def test_a_line_to_the_partner_does_not_answer_another_sessions_invite(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        await talk_commands.talk(kai, "eric:tty2", "")
        kai.talk.receive(_invite_frame("eric", "tty3", _ERIC_B_KEY))
        kai.talk.drain_for_agent()
        result = await talk_commands.talk(kai, "eric:tty2", "hello")
        assert not result.error
        assert wire.accepts == [_ERIC_KEY]  # the first accept, and no other
        assert wire.lines == [(_ERIC_KEY, "hello")]
        assert kai.talk.pending_invites["eric"].session_key == _ERIC_B_KEY

    async def test_a_glare_accept_names_the_tty_the_invite_gave(
        self, kai: CliContext, relay: LocalRelay, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``partnerTty' = targetTty?``: the inviter's own name for its session."""
        wire = _Wire(monkeypatch)
        await relay.update_session(
            UserSession(user="zed", tty="zedhex01", tty_name="tty4", repo="test")
        )
        await talk_commands.talk(kai, "zed:tty4", "")
        kai.talk.receive(_invite_frame("zed", "tty9", _ZED_KEY))
        assert kai.talk.drain_for_agent().auto_accept is None  # kai is below zed
        result = await talk_commands.talk(kai, "zed:tty4", "")
        assert not result.error
        assert (kai.talk.phase, kai.talk.partner_tty) == (TalkPhase.CONNECTED, "tty9")
        assert wire.accepts == [_ZED_KEY]


class TestAReAcceptOfThePartnersInvite:
    """talk.tex ``RespondToInviteWhileConnected``: the invite is consumed, the
    accept goes to the partner's subject, and a line in flight still settles."""

    async def _connected(self, kai: CliContext) -> None:
        await _register_eric(kai.relay)
        _feed_invite_from_eric(kai)
        await talk_commands.talk(kai, "eric:tty2", "")

    async def test_the_re_accept_consumes_the_invite_and_goes_to_the_partner(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        await self._connected(kai)
        _feed_invite_from_eric(kai)
        result = await talk_commands.talk(kai, "eric:tty2", "")
        assert not result.error
        assert "eric" not in kai.talk.pending_invites
        assert wire.accepts == [_ERIC_KEY, _ERIC_KEY]
        assert (kai.talk.phase, kai.talk.partner_key) == (
            TalkPhase.CONNECTED,
            _ERIC_KEY,
        )

    async def test_a_line_in_flight_through_a_re_accept_is_reported_once(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        await self._connected(kai)
        wire.line_gate = asyncio.Event()
        typing = asyncio.create_task(talk_commands.talk(kai, "eric:tty2", "first"))
        await wire.entered()
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(talk_commands.talk(kai, "eric:tty2", ""))
        await _until_accept_begins(kai)
        wire.line_gate.set()
        typed, accepted = await typing, await accepting
        # The re-accept went only after the line in flight finished.
        assert wire.order[-2:] == [
            ("message", _ERIC_KEY, "first"),
            ("accept", _ERIC_KEY, ""),
        ]
        assert wire.accepts == [_ERIC_KEY, _ERIC_KEY]
        readout = (await TalkReadout.take(kai)).text()
        assert (typed.error, typed.text) == (False, "Sent to eric:tty2:\n   first")
        assert "first" not in accepted.text
        assert "first" not in readout
        assert wire.lines == [(_ERIC_KEY, "first")]


async def test_a_mutual_auto_accept_leaves_a_line_in_flight_to_settle(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """talk.tex ``MutualAutoAccept``: ``sending' = sending``."""
    wire = _Wire(monkeypatch)
    wire.line_gate = asyncio.Event()
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
    )
    kai.talk.receive(_invite_frame("eric", "tty2", _ERIC_KEY))
    _eric_accepts_kais_invite(kai)
    sending = asyncio.create_task(kai.talk.lines.sending())  # what the feed runs
    await wire.entered()
    assert kai.talk.drain_for_agent().auto_accept is not None
    assert kai.talk.phase is TalkPhase.CONNECTED
    in_flight = kai.talk.lines.outbox.in_flight
    assert in_flight is not None
    assert in_flight.line == "first"
    wire.line_gate.set()
    await sending
    assert wire.lines == [(_ERIC_KEY, "first")]
    assert (await TalkReadout.take(kai)).text().count(_went("first")) == 1
