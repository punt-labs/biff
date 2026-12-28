"""``biff talk`` runs as a client of biffd: invite, converse, hang up."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.cli.daemon import DaemonCommand
from biff.cli.link import DaemonLink
from biff.cli.talk import TalkConversation
from biff.client.errors import RequestTimeoutError
from biff.commands.cli_console import Tick
from biff.commands.cli_talk_outcome import TalkEnded, TalkOutcome
from biff.commands.cli_talk_view import TalkView
from biff.commands.repl_display import ReplDisplay
from biff.wire._formatting import HEADER_PREFIX
from biff.wire.line_report import LineReport
from biff.wire.unreadable_reply import UnreadableReplyError
from tests._reading import quiet_reading
from tests.test_daemon.terminal import Screen, Typist


def _say_into(shown: list[str]) -> Callable[..., None]:
    """Return a ``console.say`` that keeps the text and ignores the options."""

    def say(text: str = "", **_options: object) -> None:
        shown.append(text)

    return say


def _say_nothing(_text: str = "", **_options: object) -> None:
    """Take what ``console.say`` is given and show nothing."""


if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.test_daemon.conftest import Harness
    from tests.test_daemon.talk_bus import TalkBus


def _command(harness: Harness) -> DaemonCommand:
    return DaemonCommand(
        user_override="kai",
        session_ref=None,
        run_dir=harness.run_dir,
        nudge=lambda: harness.daemon.port,
    )


def _data(reply: object) -> dict[str, object]:
    return cast("dict[str, dict[str, object]]", reply)["data"]


async def test_biff_talk_invites_converses_and_hangs_up(
    harness: Harness, repo: Path, bus: TalkBus, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bus is not None
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    typist, screen = Typist(), Screen(capsys)

    talk = asyncio.create_task(
        TalkConversation.alone(_command(harness), eric_at, "hello", read=typist)
    )
    await screen.shows(f"Waiting for {eric_at} to respond")

    # Eric sees the invite and accepts with a line of his own.
    async with asyncio.timeout(5.0):
        invites: list[dict[str, str]] = []
        while not invites:
            seen = _data(await eric.request("talk_read"))
            invites = cast("list[dict[str, str]]", seen["invites"])
            await asyncio.sleep(0.01)
    kai_at = f"kai:{invites[0]['tty']}"
    await eric.request("talk", to=kai_at, message="hi kai")
    await screen.shows(f"Connected to {eric_at}")
    await screen.shows("hi kai")
    await screen.shows("you> hello")  # echoed once it was sent, after the accept

    typist.type("what's up")
    async with asyncio.timeout(5.0):
        lines: list[str] = []
        while len(lines) < 2:
            seen = _data(await eric.request("talk_read"))
            lines += cast("list[str]", seen["lines"])
            await asyncio.sleep(0.01)
    assert lines == [
        f"{HEADER_PREFIX}{kai_at}: hello",  # the opening line, after the accept
        f"{HEADER_PREFIX}{kai_at}: what's up",
    ]

    typist.type("end")
    assert await asyncio.wait_for(talk, timeout=5.0) is True
    await screen.shows(f"Talk with {eric_at} ended.")
    ended = _data(await eric.request("talk_read"))
    assert ended["ended"] is True


@pytest.mark.usefixtures("repo")
async def test_biff_talk_is_refused_on_a_relay_that_carries_no_talk(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    typist, screen = Typist(), Screen(capsys)
    talked = await TalkConversation.alone(
        _command(harness), "eric:tty1", "", read=typist
    )
    await screen.shows("Talk requires a NATS relay connection.")
    assert talked is False


@pytest.mark.usefixtures("repo")
async def test_biff_talk_to_someone_offline_says_so_and_fails(
    harness: Harness, bus: TalkBus, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bus is not None
    typist, screen = Typist(), Screen(capsys)
    talked = await TalkConversation.alone(
        _command(harness), "nobody:tty1", "", read=typist
    )
    await screen.shows("nobody is not online.")
    assert talked is False


async def test_a_line_outside_a_talk_invites_no_one(
    harness: Harness, repo: Path, bus: TalkBus
) -> None:
    """A line typed after a read took the hangup must not start a new talk."""
    assert bus is not None
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    link = await DaemonLink.open(_command(harness))
    try:
        sent = await link.talk_line(eric_at, "still there?")
    finally:
        await link.close()
    assert (sent.error, sent.joined, sent.phase) == (True, False, "idle")
    seen = _data(await eric.request("talk_read"))
    assert seen["invites"] == []


@pytest.mark.usefixtures("capsys")
async def test_a_warning_is_shown_when_the_owed_accept_never_reached_the_partner() -> (
    None
):
    """A mutual-invite auto-accept that could not be sent must not look connected."""
    link = MagicMock()
    link.pump.lost = ""
    link.talk_read = AsyncMock(
        return_value=quiet_reading(
            accept_published=False, phase="connected", peer="eric:tty2"
        )
    )
    console = MagicMock()
    shown: list[str] = []
    console.say = _say_into(shown)
    conversation = TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=MagicMock(invites=MagicMock(return_value=[])),
        prompt="you> ",
    )

    connected = await conversation._accepted("eric:tty2")

    assert connected is True  # locally connected: proceed, but say so
    assert any("may not have" in line for line in shown)


@pytest.mark.usefixtures("repo")
async def test_a_plan_that_cannot_be_set_is_logged_and_never_ends_the_talk(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    link = await DaemonLink.open(_command(harness))
    await harness.daemon.stop()
    with caplog.at_level(logging.DEBUG, logger="biff.cli.link"):
        await link.set_plan("talking to eric:tty2")  # the connection is gone
    await link.close()
    assert [r.exc_info is not None for r in caplog.records] == [True]


async def test_biff_talk_fails_when_biffd_is_lost_mid_talk(
    harness: Harness, repo: Path, bus: TalkBus, capsys: pytest.CaptureFixture[str]
) -> None:
    assert bus is not None
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    typist, screen = Typist(), Screen(capsys)
    talk = asyncio.create_task(
        TalkConversation.alone(_command(harness), eric_at, "", read=typist)
    )
    await screen.shows("Waiting for")
    await harness.daemon.stop()
    assert await asyncio.wait_for(talk, timeout=5.0) is False
    screen.refresh()
    assert "biffd connection lost" in screen.err


async def test_a_line_typed_while_waiting_is_named_as_not_sent(
    harness: Harness, repo: Path, bus: TalkBus, capsys: pytest.CaptureFixture[str]
) -> None:
    """No talk is open yet: the line goes nowhere, and the person is told so."""
    assert bus is not None
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    typist, screen = Typist(), Screen(capsys)
    talk = asyncio.create_task(
        TalkConversation.alone(_command(harness), eric_at, "", read=typist)
    )
    await screen.shows("Waiting for")
    typist.type("are you there?")
    await screen.shows(
        f"{eric_at} has not answered yet, so this line was not sent: are you there?"
    )
    typist.type("end")
    assert await asyncio.wait_for(talk, timeout=5.0) is True  # a cancel is no failure
    await screen.shows(f"Talk with {eric_at} cancelled.")


@pytest.mark.usefixtures("capsys")
async def test_a_hangup_that_arrives_with_the_accept_ends_the_wait() -> None:
    link = MagicMock()
    link.pump.lost = ""
    link.talk_read = AsyncMock(
        return_value=quiet_reading(ended=True)  # accept and end drained together
    )
    console = MagicMock()
    shown: list[str] = []
    console.say = _say_into(shown)
    conversation = TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=MagicMock(
            invites=MagicMock(return_value=[]), dropped=MagicMock(return_value=[])
        ),
        prompt="you> ",
    )

    connected = await conversation._accepted("eric:tty2")

    assert connected is False
    assert any("ended" in line for line in shown)


async def test_the_wait_for_an_accept_reports_lines_the_queue_lost() -> None:
    link = MagicMock()
    link.pump.lost = ""
    link.talk_read = AsyncMock(
        return_value=quiet_reading(dropped=2, phase="inviting", peer="eric:tty2")
    )
    console = MagicMock()
    shown: list[str] = []
    console.say = _say_into(shown)
    conversation = TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )

    await conversation._accepted("eric:tty2")

    assert any("2 talk lines were lost" in line for line in shown)


async def test_biff_talk_fails_when_no_one_answers_and_sends_no_opening(
    harness: Harness,
    repo: Path,
    bus: TalkBus,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert bus is not None
    monkeypatch.setattr("biff.cli.talk.INVITE_WAIT_SECONDS", 0.3)
    monkeypatch.setattr("biff.commands.cli_console._WAKE_SECONDS", 0.1)
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    typist, screen = Typist(), Screen(capsys)
    talked = await TalkConversation.alone(
        _command(harness), eric_at, "the opening line", read=typist
    )
    screen.refresh()
    assert talked is False  # biff talk exits 1
    assert "timed out: no one answered" in screen.err
    seen = _data(await eric.request("talk_read"))
    assert seen["lines"] == []  # the opening line was never sent


def _waiting(phase: str) -> TalkConversation:
    """A conversation whose invite deadline has already passed."""
    link = MagicMock()
    link.pump.lost = ""
    link.talk_read = AsyncMock(
        return_value=quiet_reading(phase=phase, peer="eric:tty2")
    )
    link.talk_end = AsyncMock(return_value=MagicMock(error=False))
    console = MagicMock()
    console.say = _say_nothing
    console.complain = MagicMock()
    console.next = AsyncMock(return_value=Tick.IDLE)
    return TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )


async def test_an_acceptance_held_at_the_deadline_connects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("biff.cli.talk.INVITE_WAIT_SECONDS", 0.0)
    conversation = _waiting("connected")
    assert await conversation._await_accept("eric:tty2") is True
    conversation._link.talk_end.assert_not_awaited()  # type: ignore[attr-defined]


async def test_no_acceptance_at_the_deadline_withdraws(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("biff.cli.talk.INVITE_WAIT_SECONDS", 0.0)
    conversation = _waiting("inviting")
    assert await conversation._await_accept("eric:tty2") is False
    conversation._link.talk_end.assert_awaited_once()  # type: ignore[attr-defined]


async def test_a_first_line_reported_after_connected_is_echoed() -> None:
    """The accept's send can settle after the read that printed Connected."""
    link = MagicMock()
    link.pump.lost = ""
    link.talk_read = AsyncMock(
        return_value=quiet_reading(
            reports=(_report("sent", "hello"),), phase="connected", peer="eric:tty2"
        )
    )
    console = MagicMock()
    console.prompt = "you> "
    shown: list[str] = []
    console.say = _say_into(shown)
    conversation = TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )

    await conversation._show_arrivals()

    assert "you> hello" in shown


def _report(outcome: str, line: str, *, partner: str = "eric:tty2") -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": partner, "outcome": outcome}
    )


def _noted(
    link: MagicMock, shown: list[str], *, ticks: AsyncMock | None = None
) -> TalkConversation:
    """A conversation over *link* that records what it shows in *shown*.

    *ticks*, when given, is the console's ``next``: what the user types or the
    idle ticks a wait loop reads.  None leaves the plain mock's.
    """
    link.pump.lost = ""
    console = MagicMock()
    if ticks is not None:
        console.next = ticks
    console.prompt = "you> "
    console.say = _say_into(shown)
    console.complain = shown.append
    return TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )


async def test_an_accept_and_hangup_read_together_still_name_the_first_lines() -> None:
    link = MagicMock()
    link.talk_read = AsyncMock(
        return_value=quiet_reading(
            ended=True,
            reports=(
                _report("sent", "sent-one"),
                _report("maybe_sent", "lost-one"),
                _report("not_sent", "old-one", partner="bob:tty3"),
            ),
        )
    )
    shown: list[str] = []
    assert await _noted(link, shown)._accepted("eric:tty2") is False
    text = "\n".join(shown)
    assert "Your line went to eric:tty2: sent-one" in text
    assert "Warning: your line to eric:tty2 may not have been sent: lost-one" in text
    assert "Warning: your line to bob:tty3 was not sent: old-one" in text


async def test_a_hangup_shows_the_notes_biffd_returns() -> None:
    link = MagicMock()
    note = "⚠ Your line to eric:tty2 may not have been sent: hello"
    link.talk_end = AsyncMock(
        return_value=TalkEnded(
            text=f"Talk session with eric ended. {note}", error=False, notes=(note,)
        )
    )
    shown: list[str] = []
    await _noted(link, shown)._withdraw()
    assert shown == [f"\r\x1b[K{note}"]


async def test_an_invite_reply_shows_its_notes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = MagicMock()
    note = "⚠ Your line to bob:tty3 was not sent: old"
    link.talk = AsyncMock(
        return_value=TalkOutcome(
            text=f"Invite sent to eric:tty2. When they accept... {note}",
            error=False,
            phase="inviting",
            peer="eric:tty2",
            notes=(note,),
            joined=True,
        )
    )
    link.set_plan = AsyncMock()
    shown: list[str] = []
    monkeypatch.setattr(
        TalkConversation, "_await_accept", AsyncMock(return_value=False)
    )
    await _noted(link, shown)._talk("eric:tty2", "")
    assert note in shown


async def test_an_accept_and_hangup_read_together_end_the_wait_at_once() -> None:
    """The wait stops on that read: no further ticks, no withdraw, no timeout."""
    link = MagicMock()
    link.talk_read = AsyncMock(
        return_value=quiet_reading(ended=True, reports=(_report("sent", "hello"),))
    )
    link.talk_end = AsyncMock()
    shown: list[str] = []
    ticks = AsyncMock(side_effect=[Tick.IDLE, Tick.IDLE, "end"])
    conversation = _noted(link, shown, ticks=ticks)
    assert await conversation._await_accept("eric:tty2") is False
    assert ticks.await_count == 1
    link.talk_end.assert_not_awaited()
    assert not conversation._timed_out
    assert not any("cancelled" in line or "timed out" in line for line in shown)
    assert "\r\x1b[KYour line went to eric:tty2: hello" in shown


async def test_an_accept_and_hangup_read_at_the_deadline_is_no_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("biff.cli.talk.INVITE_WAIT_SECONDS", 0.0)
    link = MagicMock()
    link.talk_read = AsyncMock(return_value=quiet_reading(ended=True))
    link.talk_end = AsyncMock()
    shown: list[str] = []
    conversation = _noted(link, shown, ticks=AsyncMock(return_value=Tick.IDLE))
    assert await conversation._await_accept("eric:tty2") is False
    link.talk_end.assert_not_awaited()
    assert not conversation._timed_out
    assert not any("timed out" in line for line in shown)


async def test_a_failed_hangup_shows_its_text_once() -> None:
    link = MagicMock()
    note = "⚠ Your line to eric:tty2 may not have been sent: hello"
    link.talk_end = AsyncMock(
        return_value=TalkEnded(
            text=f"Talk session with eric ended locally, but... {note}",
            error=True,
            notes=(note,),
        )
    )
    shown: list[str] = []
    await _noted(link, shown)._withdraw()
    assert len(shown) == 1
    assert shown[0].count("hello") == 1


@pytest.mark.parametrize(
    "error",
    [TimeoutError("no reply"), UnreadableReplyError("garbled")],
    ids=["timeout", "unreadable"],
)
async def test_a_hangup_biffd_cannot_confirm_says_so(error: Exception) -> None:
    link = MagicMock()
    link.talk_end = AsyncMock(side_effect=error)
    shown: list[str] = []
    await _noted(link, shown)._withdraw()
    assert any(
        "could not confirm the talk ended" in line
        and "may be lost" in line
        and "talk_read" not in line
        for line in shown
    )


async def test_an_accept_whose_line_failed_still_opens_the_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    link = MagicMock()
    warning = "⚠ Your line did not reach them; send it again: hi"
    link.talk = AsyncMock(
        return_value=TalkOutcome(
            text=f"Connected to eric:tty2 — accepted their invite.\n{warning}",
            error=True,
            phase="connected",
            peer="eric:tty2",
            notes=(warning,),
            joined=True,
        )
    )
    link.set_plan = AsyncMock()
    shown: list[str] = []
    conversing = AsyncMock()
    monkeypatch.setattr(TalkConversation, "_converse", conversing)
    await _noted(link, shown)._talk("eric:tty2", "hi")
    conversing.assert_awaited_once_with("eric:tty2")
    assert sum(warning in line for line in shown) == 1


async def test_a_refusal_while_the_session_talks_to_another_never_joins_that_talk(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A refused talk shows why and exits 1; another terminal's talk is left alone."""
    refusal = "Already in a talk with alice:tty1 — use talk_end (or 'end') first."
    link = MagicMock()
    link.talk = AsyncMock(
        return_value=TalkOutcome(
            text=refusal,
            error=True,
            phase="connected",
            peer="alice:tty1",
            notes=(),
            joined=False,
        )
    )
    link.set_plan = AsyncMock()
    link.talk_end = AsyncMock()
    shown: list[str] = []
    conversing = AsyncMock()
    monkeypatch.setattr(TalkConversation, "_converse", conversing)
    assert await _noted(link, shown)._talk("bob:tty2", "hi") is False
    conversing.assert_not_awaited()
    link.set_plan.assert_not_awaited()
    link.talk_end.assert_not_awaited()
    assert shown == [refusal]


async def test_a_reply_that_joined_no_talk_never_converses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An accept that outlived its talk is no error, yet there is no talk to enter."""
    outlived = "Accepted eric:tty2, but the talk has since ended."
    link = MagicMock()
    link.talk = AsyncMock(
        return_value=TalkOutcome(
            text=outlived,
            error=False,
            phase="inviting",
            peer="bob:tty3",
            notes=(),
            joined=False,
        )
    )
    link.set_plan = AsyncMock()
    link.talk_end = AsyncMock()
    shown: list[str] = []
    conversing = AsyncMock()
    monkeypatch.setattr(TalkConversation, "_converse", conversing)
    assert await _noted(link, shown)._talk("eric:tty2", "") is True
    assert shown == [outlived]
    conversing.assert_not_awaited()
    link.set_plan.assert_not_awaited()
    link.talk_end.assert_not_awaited()


_UNREADABLE = UnreadableReplyError(
    "biffd sent a talk reading this biff cannot read; run: biff daemon restart"
)


async def test_an_unreadable_read_in_a_talk_is_shown_once_and_never_hangs_up() -> None:
    """The partner is still there: only the user's 'end' ends the talk."""
    link = MagicMock()
    link.talk_read = AsyncMock(side_effect=_UNREADABLE)
    link.talk_end = AsyncMock(return_value=TalkEnded(text="", error=False, notes=()))
    shown: list[str] = []
    ticks = AsyncMock(side_effect=[Tick.IDLE, Tick.IDLE, "end"])

    await _noted(link, shown, ticks=ticks)._converse("eric:tty2")

    assert link.talk_read.await_count == 2
    link.talk_end.assert_awaited_once()  # the user's 'end', nothing earlier
    complaints = [line for line in shown if "biff daemon restart" in line]
    assert len(complaints) == 1, shown
    assert "may be lost" in complaints[0]


async def test_an_unreadable_read_while_waiting_keeps_waiting() -> None:
    link = MagicMock()
    link.talk_read = AsyncMock(
        side_effect=[_UNREADABLE, quiet_reading(phase="connected", peer="eric:tty2")]
    )
    link.talk_end = AsyncMock()
    shown: list[str] = []
    ticks = AsyncMock(return_value=Tick.IDLE)
    conversation = _noted(link, shown, ticks=ticks)

    assert await conversation._await_accept("eric:tty2") is True

    link.talk_end.assert_not_awaited()
    assert sum("biff daemon restart" in line for line in shown) == 1


_REASON = "biffd sent a talk reply this biff cannot read; run: biff daemon restart"


def _carrying(taken: str) -> UnreadableReplyError:
    return UnreadableReplyError.carrying(_REASON, taken)


async def test_an_unreadable_reply_to_a_line_names_it_and_the_talk_goes_on() -> None:
    link = MagicMock()
    link.talk_line = AsyncMock(side_effect=_carrying("Sent to eric:tty2."))
    link.talk_end = AsyncMock(return_value=TalkEnded(text="", error=False, notes=()))
    shown: list[str] = []
    ticks = AsyncMock(side_effect=["typed line", "end"])

    await _noted(link, shown, ticks=ticks)._converse("eric:tty2")

    text = "\n".join(shown)
    assert "Sent to eric:tty2." in text
    assert "may or may not have been sent: typed line" in text
    link.talk_end.assert_awaited_once()  # only the user's 'end'


async def test_an_unreadable_reply_to_the_invite_is_shown_and_fails() -> None:
    link = MagicMock()
    link.talk = AsyncMock(side_effect=_carrying("Invited eric:tty2."))
    link.set_plan = AsyncMock()
    shown: list[str] = []

    assert await _noted(link, shown).run("eric:tty2", "") is False

    assert any(_REASON in line and "Invited eric:tty2." in line for line in shown)
    link.set_plan.assert_not_awaited()


async def test_an_unreadable_reply_to_the_invite_says_how_to_end_what_it_began() -> (
    None
):
    """biffd may have accepted: the user is told how to reach that talk and end it."""
    link = MagicMock()
    link.talk = AsyncMock(side_effect=_carrying(""))
    link.talk_end = AsyncMock()
    shown: list[str] = []

    assert await _noted(link, shown).run("eric:tty2", "") is False

    assert any(
        "biffd may have invited eric:tty2 or accepted their invite" in line
        and "ends that talk when this biff talk exits" in line
        for line in shown
    ), shown
    link.talk_end.assert_not_awaited()  # the session may hold another terminal's talk


async def test_a_talk_biff_talk_leaves_by_exiting_is_ended_for_the_peer(
    harness: Harness, repo: Path, bus: TalkBus
) -> None:
    """What the unreadable-invite note promises: exiting ends what biffd began."""
    assert bus is not None
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    status = cast("dict[str, dict[str, str]]", await eric.request("status"))
    eric_at = f"eric:{status['data']['tty_name']}"
    link = await DaemonLink.open(_command(harness))
    try:
        await link.talk(eric_at, "")  # its reply unread, as it were
        async with asyncio.timeout(5.0):
            invites: list[dict[str, str]] = []
            while not invites:
                seen = _data(await eric.request("talk_read"))
                invites = cast("list[dict[str, str]]", seen["invites"])
                await asyncio.sleep(0.01)
        await eric.request("talk", to=f"kai:{invites[0]['tty']}", message="")
    finally:
        await link.close()  # biff talk exits
    async with asyncio.timeout(5.0):
        ended = False
        while not ended:
            ended = bool(_data(await eric.request("talk_read"))["ended"])
            await asyncio.sleep(0.01)


async def test_a_line_whose_talk_ended_ends_the_conversation() -> None:
    """biffd refused the line: the talk it was typed into is over."""
    refused = "Your talk with eric:tty2 ended, so this line was not sent."
    link = MagicMock()
    link.talk_line = AsyncMock(
        return_value=TalkOutcome(
            text=refused,
            error=True,
            phase="idle",
            peer="kai:tty1",
            notes=(),
            joined=False,
        )
    )
    link.talk_read = AsyncMock(return_value=quiet_reading())
    link.talk_end = AsyncMock()
    shown: list[str] = []
    ticks = AsyncMock(side_effect=["hi", Tick.IDLE])

    await _noted(link, shown, ticks=ticks)._converse("eric:tty2")

    text = "\n".join(shown)
    assert refused in text
    assert "Talk with eric:tty2 ended." in text
    link.talk_end.assert_not_awaited()
    link.talk_line.assert_awaited_once_with("eric:tty2", "hi")


async def test_a_deadline_after_an_unreadable_reading_never_says_no_one_answered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("biff.cli.talk.INVITE_WAIT_SECONDS", 0.0)
    link = MagicMock()
    link.talk_read = AsyncMock(side_effect=_UNREADABLE)
    link.talk_end = AsyncMock(return_value=TalkEnded(text="", error=False, notes=()))
    shown: list[str] = []
    conversation = _noted(link, shown, ticks=AsyncMock(return_value=Tick.IDLE))

    assert await conversation._await_accept("eric:tty2") is False

    text = "\n".join(shown)
    assert "no one answered" not in text
    assert "whether eric:tty2 answered could not be read" in text
    link.talk_end.assert_awaited_once()


async def test_each_unreadable_reading_shows_what_biffd_took_and_why_once() -> None:
    link = MagicMock()
    link.talk_read = AsyncMock(
        side_effect=[
            _carrying("▶ eric:tty2: one"),
            _carrying("▶ eric:tty2: two"),
            _carrying("No pending talk activity.\nIn a talk with eric:tty2."),
        ]
    )
    link.talk_end = AsyncMock(return_value=TalkEnded(text="", error=False, notes=()))
    shown: list[str] = []
    ticks = AsyncMock(side_effect=[Tick.IDLE, Tick.IDLE, Tick.IDLE, "end"])

    await _noted(link, shown, ticks=ticks)._converse("eric:tty2")

    text = "\n".join(shown)
    assert (text.count("one"), text.count("two"), text.count(_REASON)) == (1, 1, 1)
    assert "No pending talk activity." not in text
    assert "In a talk with" not in text
    assert "may be lost" not in text


async def test_an_unreadable_complaint_clears_the_line_and_redraws_the_prompt() -> None:
    link = MagicMock()
    link.talk_read = AsyncMock(side_effect=_UNREADABLE)
    link.talk_end = AsyncMock(return_value=TalkEnded(text="", error=False, notes=()))
    shown: list[str] = []
    ticks = AsyncMock(side_effect=[Tick.IDLE, "end"])

    await _noted(link, shown, ticks=ticks)._converse("eric:tty2")

    at = next(i for i, line in enumerate(shown) if "biff daemon restart" in line)
    assert (shown[at - 1], shown[at + 1]) == ("\r\033[K", "you> ")


async def test_an_unreadable_hangup_shows_the_lines_biffd_named() -> None:
    note = "⚠ Your line to eric:tty2 may not have been sent: hello"
    link = MagicMock()
    link.talk_end = AsyncMock(side_effect=_carrying(note))
    shown: list[str] = []

    await _noted(link, shown)._withdraw()

    text = "\n".join(shown)
    assert "could not confirm the talk ended" in text
    assert note in text
    assert "may be lost" not in text


async def test_a_line_biffd_does_not_answer_in_time_is_named_and_the_talk_goes_on() -> (
    None
):
    link = MagicMock()
    link.talk_line = AsyncMock(side_effect=RequestTimeoutError("talk timed out"))
    shown: list[str] = []
    await _noted(link, shown)._send("eric:tty2", "typed line")
    assert any(
        "may not have been sent" in line and "typed line" in line for line in shown
    ), shown
