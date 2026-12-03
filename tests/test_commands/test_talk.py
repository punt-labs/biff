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
from biff.formatting import format_talk_echo
from biff.models import BiffConfig, UserSession
from biff.pending_invites import MAX_PENDING_INVITES
from biff.relay import LocalRelay
from biff.talk_state import PENDING_INVITE_TTL, TalkState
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


_LOST_LIVE = "⚠ Your first line may not have reached them; send it again if needed"


class _Wire:
    """Records the lines and accepts kai publishes; either can wait on a gate."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.lines: list[tuple[str, str]] = []
        self.accepts: list[str] = []
        self.line_gate: asyncio.Event | None = None
        self.accept_gate: asyncio.Event | None = None
        self.line_entered = asyncio.Event()
        wire = self

        async def send_message(_state: TalkState, *, to_key: str, body: str) -> None:
            wire.line_entered.set()
            if wire.line_gate is not None:
                await wire.line_gate.wait()
            wire.lines.append((to_key, body))

        async def send_accept(_state: TalkState, *, to_key: str) -> None:
            if wire.accept_gate is not None:
                await wire.accept_gate.wait()
            wire.accepts.append(to_key)

        monkeypatch.setattr(TalkState, "send_message", send_message)
        monkeypatch.setattr(TalkState, "send_accept", send_accept)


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
    async def test_accept_connects_and_consumes(self, kai: CliContext) -> None:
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
        lowered = result.text.lower()
        assert "sent:" in lowered
        assert "on my way" in lowered
        assert kai.talk.phase is TalkPhase.CONNECTED

    @pytest.mark.parametrize(("message", "sent"), [("second", "second"), ("", "first")])
    async def test_a_glare_accept_sends_one_opening_line(
        self,
        kai: CliContext,
        monkeypatch: pytest.MonkeyPatch,
        message: str,
        sent: str,
    ) -> None:
        """Both invited each other: the accept's own line supersedes the held one.

        talk.tex RespondToInviteWhileInviting, SendAcceptLine.
        """
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        result = await _accept_eric(kai, message)
        assert wire.lines == [(_ERIC_KEY, sent)]
        assert format_talk_echo("Sent:", sent) in result.text
        assert kai.talk.opening.held == ""  # no second line on the next read

    async def test_a_glare_accept_with_its_own_line_names_the_line_dropped(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The accept's own line replaces the invite's line; the reply says so.

        talk.tex RespondToInviteWhileInviting.
        """
        _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        result = await _accept_eric(kai, "second")
        assert not result.error
        assert "Your invite's first line was not sent: first" in result.text

    async def test_an_accept_during_the_opening_send_keeps_that_lines_report(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The held line already left with eric's accept; it is still reported."""
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        opening = asyncio.create_task(kai.talk.send_opening())  # what the feed runs
        await wire.line_entered.wait()
        accepting = asyncio.create_task(_accept_eric(kai, "second"))
        await asyncio.sleep(0)
        wire.line_gate.set()
        await opening
        await accepting
        assert sorted(wire.lines) == [(_ERIC_KEY, "first"), (_ERIC_KEY, "second")]
        assert kai.talk.opening.take_sent() == "first"

    async def test_an_accept_after_the_opening_went_keeps_that_lines_report(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.send_opening()
        await _accept_eric(kai, "second")
        assert wire.lines == [(_ERIC_KEY, "first"), (_ERIC_KEY, "second")]
        assert kai.talk.opening.take_sent() == "first"

    async def test_a_talk_ended_during_the_accept_sends_no_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex LocalEnd clears acceptLinePending, so SendAcceptLine is off."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "hello"))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        result = await accepting
        assert wire.lines == []
        assert kai.talk.phase is TalkPhase.IDLE
        assert "Sent:" not in result.text
        assert "the talk has since ended" in result.text
        assert result.error
        assert "⚠ Your first line was not sent: hello" in result.text

    async def test_a_talk_ended_and_begun_again_during_the_accept_sends_no_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new talk with the same partner is not the talk the accept joined."""
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "hello"))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="new"
        )
        wire.accept_gate.set()
        result = await accepting
        assert wire.lines == []
        assert result.error
        assert "⚠ Your first line was not sent: hello" in result.text
        assert "Connected to" not in result.text
        assert kai.talk.opening.held == "new"

    async def test_a_glare_line_superseded_in_flight_never_goes_later(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex RespondToInviteWhileInviting, SettleOpeningSupersededFailed."""
        sent: list[str] = []
        first_in_flight, release = asyncio.Event(), asyncio.Event()

        async def send_message(_state: TalkState, *, to_key: str, body: str) -> None:
            del to_key
            if body == "first" and not first_in_flight.is_set():
                first_in_flight.set()
                await release.wait()
                msg = "relay unreachable"
                raise TimeoutError(msg)
            sent.append(body)

        async def send_accept(_state: TalkState, *, to_key: str) -> None:
            del to_key

        monkeypatch.setattr(TalkState, "send_message", send_message)
        monkeypatch.setattr(TalkState, "send_accept", send_accept)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.send_opening())
        await first_in_flight.wait()
        await _accept_eric(kai, "second")
        release.set()
        await sending
        text = (await TalkReadout.take(kai)).text()
        assert sent == ["second"]
        assert kai.talk.opening.held == ""
        assert "⚠ Your first line was not sent: first" in text  # the relay refused it
        assert f"{_LOST_LIVE}: first" not in text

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

        talk.tex RespondToInviteWhileConnected: a failed publish changes nothing.
        """
        self._connected_with_a_line_owed(kai)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert result.error
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert kai.talk.opening.held == "hi"
        assert "still connected" in result.text
        assert "eric" in kai.talk.pending_invites

    async def test_a_failed_re_accept_names_its_own_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex RespondToInviteWhileConnected: the new line never went."""
        self._connected_with_a_line_owed(kai)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "new line")
        assert result.error
        assert "still connected" in result.text
        assert "⚠ Your line was not sent; send it again: new line" in result.text

    async def test_a_re_accept_sends_the_owed_first_line_before_its_own(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Connected, first line owed: a re-accept's line never goes before it."""
        self._connected_with_a_line_owed(kai)
        sent: list[str] = []

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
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

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
            if body == "hi":
                raise TimeoutError(to_key)
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        result = await _accept_eric(kai, "typed")
        assert result.error
        assert sent == []
        assert kai.talk.opening.held == "hi"
        assert "first line" in result.text
        assert "typed" in result.text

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

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
            if body == "hi":
                await gate.wait()
            sent.append(body)

        monkeypatch.setattr(TalkState, "send_message", wire)
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "typed"))
        while not kai.talk.opening.sending:
            await asyncio.sleep(0)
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
        assert "typed" in result.text

    async def test_a_failed_accept_whose_invite_the_full_list_dropped_says_so(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Newer inviters filled the list: "try again" would send a new invite.

        The invite put back is the oldest, so the cap drops it; the reply must
        not send the user to retry an accept that no longer exists.
        """
        _feed_invite_from_eric(kai)

        async def refused_once_the_list_filled(
            _talk: TalkState, *, to_key: str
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

        async def refused_after_the_deadline(_talk: TalkState, *, to_key: str) -> None:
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

        async def refused_after_a_newer_invite(talk: TalkState, *, to_key: str) -> None:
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

        async def refused_after_a_newer_invite(talk: TalkState, *, to_key: str) -> None:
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

        async def refused_after_a_bad_invite(talk: TalkState, *, to_key: str) -> None:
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
        assert "⚠ Your first line was not sent: hello" in result.text

    async def test_a_read_while_inviting_raises_no_warning(
        self, kai: CliContext
    ) -> None:
        """talk.tex SendInvite: the line waits for the accept; nothing failed."""
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        reading = await TalkReadout.take(kai)
        assert "⚠" not in reading.text()
        assert not reading.opening_unsent
        assert kai.talk.opening.held == "hi"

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
        """The invite resumes, so the line on its way is still this talk's.

        talk.tex: the failed accept never happened.  The send settles in the
        same talk, and the next read says it went; the reply calls nothing lost.
        """
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        sending = asyncio.create_task(kai.talk.send_opening())
        await wire.line_entered.wait()
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        wire.line_gate.set()
        await sending
        assert result.error
        assert "may not have reached them" not in result.text
        assert (
            "Your first line went to them: first"
            in (await TalkReadout.take(kai)).text()
        )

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
        """A cancellation while the first line goes still reports the typed line.

        The typed line never left: it goes only after an accept that reached
        them.  It is named as a line typed, never as the talk's first line.
        """
        wire = _Wire(monkeypatch)
        self._crossed_invites(kai)
        cut = [True]

        async def cut_off(_state: TalkState, *, to_key: str, body: str) -> None:
            if cut.pop() if cut else False:
                raise asyncio.CancelledError
            wire.lines.append((to_key, body))

        monkeypatch.setattr(TalkState, "send_message", cut_off)
        with pytest.raises(asyncio.CancelledError):
            await self._fail_accept_while(
                kai, monkeypatch, lambda: _eric_accepts_kais_invite(kai), "typed"
            )
        text = (await TalkReadout.take(kai)).text()
        assert "A line you typed may not have been sent: typed" in text
        assert (
            "first line may not have reached them; send it again if needed: first"
            in (text)
        )
        assert (
            "first line may not have reached them; send it again if needed: typed"
            not in (text)
        )

    async def test_a_cut_off_accept_after_their_accept_names_the_typed_line_as_typed(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Their accept connects; ours is cut off, so the typed line never left."""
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
        text = (await TalkReadout.take(kai)).text()
        assert wire.lines == [(_ERIC_KEY, "first")]
        assert "A line you typed may not have been sent: typed" in text
        assert (
            "first line may not have reached them; send it again if needed: typed"
            not in (text)
        )

    async def test_a_refused_first_line_after_their_accept_says_it_has_not_gone(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        self._crossed_invites(kai)

        async def refused(_state: TalkState, *, to_key: str, body: str) -> None:
            msg = "relay unreachable"
            raise TimeoutError(msg)

        monkeypatch.setattr(TalkState, "send_message", refused)
        result = await self._fail_accept_while(
            kai, monkeypatch, lambda: _eric_accepts_kais_invite(kai), "typed"
        )
        assert kai.talk.phase is TalkPhase.CONNECTED
        assert result.error
        assert "first line has not gone yet; talk_read sends it again: first" in (
            result.text
        )
        assert "Your line was not sent; send it again: typed" in result.text
        assert "first line was not sent" not in result.text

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
        monkeypatch.setattr(TalkState, "send_message", _broken)
        with caplog.at_level(logging.ERROR, logger="biff.commands.talk_read"):
            text = (await TalkReadout.take(kai)).text()
        assert "you there?" in text
        assert f"{_LOST_LIVE}: first" in text
        assert [r.exc_info is not None for r in caplog.records] == [True]

    async def test_a_line_that_could_not_be_sent_reaches_a_json_client(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """biff talk draws the fields, not the text, so the field must carry it."""
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        _eric_accepts_kais_invite(kai)
        monkeypatch.setattr(TalkState, "send_message", _broken)
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["opening_failed"] == ["first"]

    async def test_an_earlier_talks_line_reaches_a_json_client(
        self, kai: CliContext
    ) -> None:
        kai.talk.opening.report_failed("old", earlier=True)
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["opening_earlier"] == ["old"]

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
        assert talk.opening.held == "first"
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
        assert kai.talk.opening.held == ""
        assert "⚠ Your line did not reach them; send it again: on my way" in (
            result.text
        )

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

    async def test_end_while_inviting_forgets_the_opening_line(
        self, kai: CliContext
    ) -> None:
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert kai.talk.opening.held == ""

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

        async def recorded(_talk: TalkState, *, to_key: str, body: str) -> None:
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

        async def recorded(_talk: TalkState, *, to_key: str, body: str) -> None:
            sent.append((to_key, body))

        async def no_accept(_talk: TalkState, *, to_key: str) -> None:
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

    _NOT_SENT = "⚠ Your first line was not sent"

    async def test_a_hangup_before_the_read_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex DrainEnd: eric hangs up while kai's line is still owed."""
        monkeypatch.setattr(TalkState, "send_message", _unreachable)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi bob"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.send_opening()  # the relay is down: held again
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
        assert "⚠ Your first line was not sent: hi bob" in result.text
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
        assert "⚠ Your first line was not sent: hi bob" in result.text
        assert self._NOT_SENT not in (await TalkReadout.take(kai)).text()

    async def test_a_failed_accept_reports_its_line_once(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """talk.tex RespondToInviteWhileInviting: the line is held again, not lost.

        The failed accept never happened, so kai's invite keeps its line for
        eric's accept; neither the reply nor a read calls it lost.
        """
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="first"
        )
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert "may not have reached them" not in result.text
        assert self._NOT_SENT not in (await TalkReadout.take(kai)).text()
        assert kai.talk.opening.held == "first"


async def test_a_read_shows_one_note_for_a_line_not_there_yet(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Owed after a failed send: the same note as a line still in flight."""
    monkeypatch.setattr(TalkState, "send_message", _unreachable)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
    )
    _eric_accepts_kais_invite(kai)
    lines = (await TalkReadout.take(kai)).text().split("\n")
    note = "Your first line has not reached them yet; talk_read reports when it does."
    assert lines.count(note) == 1
    assert not [line for line in lines if line.startswith("⚠")]


class TestEveryFirstLineIsAccounted:
    """Every first line is sent, still owed, or named once; none just vanishes."""

    _LOST = "⚠ Your first line may not have reached them"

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

    async def test_a_glare_accept_that_fails_names_the_invites_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both invited; kai answers with its own line and the accept is refused.

        Kai's invite is out again holding its first line (talk.tex); only the
        line typed with the accept is lost, and it is named as a line typed:
        "first line" there would name the wrong one.
        """
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "second")
        assert "⚠ Your line was not sent: second" in result.text
        assert "first line was not sent" not in result.text
        assert f"{self._LOST}: first" not in result.text
        assert kai.talk.phase is TalkPhase.INVITING
        assert kai.talk.opening.held == "first"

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
        both = end.text + accepted.text
        assert "⚠ Your first line was not sent: first" in both
        assert "second" in accepted.text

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
        assert "⚠ Your first line was not sent: hi" in text
        assert f"{self._LOST}: hi" not in text

    async def test_an_accept_line_cancelled_while_sending_is_named(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both invited; the accept carries the invite's line and is cut off."""
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        monkeypatch.setattr(TalkState, "send_accept", _quiet)
        monkeypatch.setattr(TalkState, "send_message", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "")
        text = (await TalkReadout.take(kai)).text()  # still live: advice given
        assert f"{self._LOST}; send it again if needed: first" in text

    async def test_talk_end_names_a_line_still_on_its_way(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        self._invite_eric(kai, "first")
        sending = asyncio.create_task(kai.talk.send_opening())
        await wire.line_entered.wait()
        result = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.line_gate.set()
        await sending
        assert f"{self._LOST}: first" in result.text

    @pytest.mark.parametrize("fails", [False, True])
    async def test_a_late_outcome_never_shows_in_the_next_talk(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch, *, fails: bool
    ) -> None:
        """The end already named eric's line; bob's talk must not hear of it."""
        gate, entered = asyncio.Event(), asyncio.Event()

        async def slow(_state: TalkState, *, to_key: str, body: str) -> None:
            del to_key, body
            entered.set()
            await gate.wait()
            if fails:
                raise TimeoutError

        monkeypatch.setattr(TalkState, "send_message", slow)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        self._invite_eric(kai, "first")
        sending = asyncio.create_task(kai.talk.send_opening())
        await entered.wait()
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        await sending
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        assert "first" not in (await TalkReadout.take(kai)).text()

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
        await kai.talk.send_opening()  # the accept arrived: the feed sent it
        end = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="priya",
            partner_tty="tty3",
            partner_key="priya:priyahex",
            opening="",
        )
        assert wire.lines == [(_ERIC_KEY, "secret for eric")]
        assert "Your first line went to them: secret for eric" in end.text
        assert "secret for eric" not in (await TalkReadout.take(kai)).text()

    async def test_a_refused_accept_names_a_line_that_already_went(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        self._invite_eric(kai, "first")
        _eric_accepts_kais_invite(kai)
        await kai.talk.send_opening()
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _unreachable)
        result = await _accept_eric(kai, "")
        assert "Your first line went to them: first" in result.text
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

    async def test_a_glare_accept_names_only_its_own_invites_line_as_unsent(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An older report may have arrived: the next read words it, not the accept."""
        _Wire(monkeypatch)
        kai.talk.opening.report_failed("older")
        _feed_invite_from_eric(kai)
        self._invite_eric(kai, "first")
        result = await _accept_eric(kai, "second")
        assert "Your invite's first line was not sent: first" in result.text
        assert "older" not in result.text
        earlier = "⚠ A first line from an earlier talk may not have reached its partner"
        assert f"{earlier}: older" in (await TalkReadout.take(kai)).text()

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
        assert (kai.talk.phase, kai.talk.opening.held) == (TalkPhase.INVITING, "hi")

    async def test_a_refused_accept_never_claims_a_later_talks_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """bob's line went in bob's talk: eric's refusal must not word it."""
        wire = _Wire(monkeypatch)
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
        await kai.talk.send_opening()
        gate.set()
        refused = await accepting
        assert wire.lines == [("bob:bobhex01", "hi bob")]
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

    async def test_a_cancel_while_freeing_them_names_the_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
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
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        wire.accept_gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        earlier = "⚠ A first line from an earlier talk was not sent to its partner"
        assert f"{earlier}: hi" in (await TalkReadout.take(kai)).text()


class TestAnEarlierTalksLine:
    """A line an earlier talk left unreported is named once, as that talk's.

    Each line here is an accept's own, cut off before the accept went, so it
    never left: it is named as not sent, never as one that may have reached.
    """

    _EARLIER = "⚠ A first line from an earlier talk was not sent to its partner"
    _MAYBE = "may not have reached"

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
        assert f"{self._EARLIER}: old" in invited.text
        assert self._MAYBE not in invited.text
        assert "old" not in (await TalkReadout.take(kai)).text()

    async def test_a_failed_invite_names_it_apart_from_its_own_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._cut_off_accept(kai, monkeypatch)
        monkeypatch.setattr(TalkState, "send_invite", _unreachable)
        invited = await self._invite_eric(kai, "new")
        assert f"{self._EARLIER}: old" in invited.text
        assert "⚠ Your first line was not sent: new" in invited.text
        assert self._MAYBE not in invited.text

    async def test_an_accept_cut_off_after_a_new_invite_is_named_as_earlier(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "old"))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        accepting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        text = (await TalkReadout.take(kai)).text()
        assert f"{self._EARLIER}: old" in text
        assert self._MAYBE not in text

    async def test_a_read_takes_an_earlier_held_line_and_names_it_once(
        self, kai: CliContext
    ) -> None:
        opening = kai.talk.opening
        opening.hold("old")
        opening.clear()  # the talk ended with the line still held
        opening.start()  # a new talk began before any read
        text = (await TalkReadout.take(kai)).text()
        assert f"{self._EARLIER}: old" in text
        assert self._MAYBE not in text
        assert "old" not in (await TalkReadout.take(kai)).text()


class TestEveryCutOffLineIsNamed:
    """Every line a cancellation or a refusal leaves is named, under its own talk."""

    _EARLIER = "⚠ A first line from an earlier talk may not have reached its partner"
    _EARLIER_UNSENT = "⚠ A first line from an earlier talk was not sent to its partner"
    _LIVE = "⚠ Your first line may not have reached them; send it again if needed"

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
        kai.talk.opening.report_failed("later")  # bob's talk's own report
        gate.set()
        result = await accepting
        assert "later" not in result.text
        assert "later" in (await TalkReadout.take(kai)).text()

    async def test_a_cut_off_accept_line_names_the_held_line_it_replaced(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        monkeypatch.setattr(TalkState, "send_message", _cancelled)
        self._glare(kai, "held")
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "mine")
        text = (await TalkReadout.take(kai)).text()
        assert "⚠ Your first line was not sent: held" in text  # the accept dropped it
        assert f"{self._LIVE}: mine" in text  # its send was cut off

    async def test_an_accept_line_cut_off_after_its_talk_ended_is_earlier(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.line_gate = asyncio.Event()
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        _feed_invite_from_eric(kai)
        accepting = asyncio.create_task(_accept_eric(kai, "old"))
        await wire.line_entered.wait()
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        self._invite_bob(kai)
        accepting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        assert f"{self._EARLIER}: old" in (await TalkReadout.take(kai)).text()

    async def test_an_outlived_accept_cut_off_names_both_its_lines(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        wire.accept_gate = asyncio.Event()
        self._glare(kai, "held")
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        accepting = asyncio.create_task(_accept_eric(kai, "mine"))
        await asyncio.sleep(0)
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        monkeypatch.setattr(TalkState, "send_end", _cancelled)
        wire.accept_gate.set()
        with pytest.raises(asyncio.CancelledError):
            await accepting
        text = (await TalkReadout.take(kai)).text()  # neither line ever left
        assert f"{self._EARLIER_UNSENT}: mine" in text
        assert f"{self._EARLIER_UNSENT}: held" in text
        assert self._EARLIER not in text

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
        assert f"{self._EARLIER}: mine" in invited.text
        assert f"{self._EARLIER_UNSENT}: held" in invited.text


class TestAReAcceptWhileConnected:
    """A re-accept's line is an ordinary line, not a first line."""

    async def test_a_refused_re_accept_says_its_line_was_not_sent(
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
        assert (
            "⚠ Your line was not sent; send it again: an ordinary line" in result.text
        )


async def test_two_lines_with_the_same_text_get_a_note_each(
    kai: CliContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The feed's line in flight and the accept's own line are two lines."""
    wire = _Wire(monkeypatch)
    wire.line_gate = asyncio.Event()
    _feed_invite_from_eric(kai)
    kai.talk.begin_invite(
        partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="same"
    )
    sending = asyncio.create_task(kai.talk.send_opening())
    await wire.line_entered.wait()
    monkeypatch.setattr(TalkState, "send_accept", _unreachable)
    result = await _accept_eric(kai, "same")
    wire.line_gate.set()
    await sending
    later = (await TalkReadout.take(kai)).text()
    assert (result.text + later).count("same") == 2


async def _quiet(*_args: object, **_kwargs: object) -> None:
    """A publish that succeeds and records nothing."""


async def _cancelled(*_args: object, **_kwargs: object) -> None:
    raise asyncio.CancelledError


class TestNoLineVanishes:
    """Every line the user typed is named once, whatever cuts its talk short."""

    async def test_a_sent_line_is_named_as_an_earlier_talks_when_a_new_one_starts(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        wire = _Wire(monkeypatch)
        _feed_invite_from_eric(kai)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hi"
        )
        _eric_accepts_kais_invite(kai)
        await kai.talk.send_opening()  # the feed sends kai's first line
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
        assert "A first line from an earlier talk went to its partner: hi" in (
            invited.text
        )
        assert "went to its partner: hi" in "".join(
            invited.json_data["notes"]  # type: ignore[index]
        )

    async def test_a_cancelled_re_accept_names_its_line(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_accept", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "an ordinary line")
        text = (await TalkReadout.take(kai)).text()
        assert "⚠ A line you typed may not have been sent: an ordinary line" in text

    async def test_a_re_accept_whose_line_is_cut_off_names_it(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        _feed_invite_from_eric(kai)
        monkeypatch.setattr(TalkState, "send_message", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await _accept_eric(kai, "an ordinary line")
        text = (await TalkReadout.take(kai)).text()
        assert "⚠ A line you typed may not have been sent: an ordinary line" in text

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
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        result = await accepting
        assert kai.talk.phase is TalkPhase.IDLE
        assert "still connected" not in result.text
        assert "send it again" not in result.text
        assert "the talk has ended" in result.text
        assert "⚠ Your line was not sent: line" in result.text

    async def test_an_end_carries_its_notes_as_a_list(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(TalkState, "send_withdraw", _quiet)
        monkeypatch.setattr(TalkState, "send_end", _quiet)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="hello"
        )
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        assert ended.json_data == {
            "notes": ["⚠ Your first line was not sent: hello"],
        }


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
        assert "⚠ Your first line was not sent: hello" in text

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
        assert "⚠ Your first line was not sent: hello" in text

    async def test_a_line_cut_off_in_a_live_talk_is_named_by_the_next_read(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        kai.talk.begin_connected(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY
        )
        monkeypatch.setattr(TalkState, "send_message", _cancelled)
        with pytest.raises(asyncio.CancelledError):
            await talk_commands.send_line(
                kai, to_key=_ERIC_KEY, display="eric:tty2", message="typed line"
            )
        text = (await TalkReadout.take(kai)).text()
        assert "⚠ A line you typed may not have been sent: typed line" in text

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
        assert "⚠ A line you typed may not have been sent: for eric" in ended.text
        await talk_commands.invite(
            kai,
            user="bob",
            relay_key="bob:bobhex01",
            display="bob:tty3",
            resolve_tty="tty3",
            message="",
        )
        assert "for eric" not in (await TalkReadout.take(kai)).text()

    async def test_an_unsent_line_left_when_a_new_talk_starts_is_an_earlier_talks(
        self, kai: CliContext
    ) -> None:
        state = kai.talk
        state.opening.report_unsent("for eric")
        state.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        assert state.opening.take_unsent() == ()
        assert state.opening.take_earlier() == ("for eric",)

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
        expected = (
            f"⚠ Your line was not sent: {line}"
            if re_accept
            else f"⚠ Your first line may not have reached them: {line}"
        )
        assert result.text.count(f": {line}") == 1
        assert expected in result.text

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
        (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        gate.set()
        result = await accepting
        assert "has since ended" in result.text
        assert "⚠ Your line was not sent: late line" in result.text
        assert "send it again" not in result.text
        assert result.text.count("late line") == 1

    async def test_a_read_carries_every_report_on_the_wire(
        self, kai: CliContext
    ) -> None:
        opening = kai.talk.opening
        opening.hold("went")
        await opening.send(_quiet_line)
        opening.report_unsent("typed")
        kai.talk.begin_invite(
            partner="bob", partner_tty="tty3", partner_key="bob:bobhex01", opening=""
        )
        opening.report_unsent("typed again")
        data = (await TalkReadout.take(kai)).result().json_data
        assert isinstance(data, dict)
        assert data["opening_earlier_sent"] == ["went"]
        assert data["opening_earlier"] == ["typed"]
        assert data["unsent"] == ["typed again"]


async def _quiet_line(_line: str) -> None:
    """A publish of one line that succeeds."""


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
        assert "⚠ Your first line was not sent: hello" in text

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
        assert "⚠ Your first line was not sent: hello" in text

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
        kai.talk.opening.report_unsent("typed line")
        kai.talk.opening.report_failed("first line", earlier=True)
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

        async def end_meanwhile(_state: TalkState, *, to_key: str, body: str) -> None:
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
    """A first line the relay refused goes before anything typed after it."""

    @staticmethod
    def _wire(monkeypatch: pytest.MonkeyPatch, *, refusing: bool) -> list[str]:
        sent: list[str] = []

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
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
        await TalkReadout.take(kai)  # the relay refuses: the line is held

    async def test_the_held_first_line_goes_before_the_typed_one(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._refused_first_line(kai, monkeypatch)
        sent = self._wire(monkeypatch, refusing=False)
        await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        assert sent == ["first", "second"]
        assert (
            "Your first line went to them: first"
            in (await TalkReadout.take(kai)).text()
        )

    async def test_a_typed_line_waits_while_the_first_line_cannot_go(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        await self._refused_first_line(kai, monkeypatch)
        result = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        assert result.error
        assert "first line" in result.text
        assert "not sent" in result.text
        assert kai.talk.opening.held == "first"

    async def test_a_typed_line_waits_while_the_first_line_is_on_its_way(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gate = asyncio.Event()
        sent: list[str] = []

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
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
        while not kai.talk.opening.sending:
            await asyncio.sleep(0)
        typed = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        gate.set()
        await reading
        again = await talk_commands.send_line(
            kai, to_key=_ERIC_KEY, display="eric:tty2", message="second"
        )
        assert (typed.error, again.error) == (True, False)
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

        async def wire(_talk: TalkState, *, to_key: str, body: str) -> None:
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
        while not kai.talk.opening.sending:
            await asyncio.sleep(0)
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
    """A line held while inviting never left, so no report says it may have."""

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
        await kai.talk.send_opening()  # the relay refuses: held again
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
        assert "⚠ Your first line was not sent: hi" in text
        assert "may not have reached them: hi" not in text

    async def test_a_line_cut_off_mid_publish_may_not_have_reached_them(
        self, kai: CliContext, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _Wire(monkeypatch)
        kai.talk.begin_invite(
            partner="eric", partner_tty="tty2", partner_key=_ERIC_KEY, opening="cut"
        )
        opening = kai.talk.opening
        publishing = asyncio.create_task(opening.send(_never))
        await asyncio.sleep(0)
        assert opening.sending == "cut"
        ended = (await talk_commands.TalkEnding.begin(kai)).reply(kai.talk)
        publishing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await publishing
        assert "may not have reached them: cut" in ended.text
        assert "was not sent: cut" not in ended.text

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
        assert "was not sent to its partner: hello" in text
        assert "may not have reached its partner: hello" not in text


async def _never(_line: str) -> None:
    await asyncio.Event().wait()
