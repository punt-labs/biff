"""A connection lost inside a request ends a talk as cleanly as one lost between them.

The daemon can die while the loop waits on the event pump (the pump records it)
or while a request is in flight (the request raises).  Both must end the talk
with the same text and the same exit status, and neither may escape as a
traceback.  Every awaited link call is exercised with a fake that raises.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, cast
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.cli.daemon import DaemonCommand
from biff.cli.link import DaemonLink
from biff.cli.repl import ReplSession
from biff.cli.repl_guard import ReplGuard
from biff.cli.talk import TalkConversation
from biff.client.errors import ConnectionLostError
from biff.commands.cli_console import Tick
from biff.commands.cli_talk_outcome import TalkEnded, TalkOutcome
from biff.commands.cli_talk_view import TalkView
from biff.commands.dispatch import Call
from biff.commands.repl_display import ReplDisplay
from biff.wire.talk_reading import TalkReading
from tests._reading import quiet_reading
from tests._unused import unused

if TYPE_CHECKING:
    from biff.client.connection import DaemonClient

LOST = ConnectionLostError("biffd closed the connection (code 1001)")


def _reading(phase: str, *, ended: bool = False) -> TalkReading:
    return quiet_reading(phase=phase, ended=ended, peer="eric:tty2")


def _outcome(phase: str) -> TalkOutcome:
    return TalkOutcome(
        text="ok",
        error=False,
        phase=phase,  # type: ignore[arg-type]
        peer="eric:tty2",
        notes=(),
        joined=phase != "idle",
    )


class _Link:
    """A link whose calls succeed, except the ones a test names."""

    def __init__(self, *, phase: str, raises: set[str]) -> None:
        self.pump = MagicMock(lost="", wake=MagicMock())
        self.raises = raises
        self.error: Exception = LOST
        self.opened = _outcome(phase)
        self.line_sent = _outcome(phase)
        self.ended = TalkEnded(text="ended", error=False, notes=())

    async def _go(self, name: str) -> None:
        if name in self.raises:
            raise self.error

    async def talk(self, to: str, message: str) -> TalkOutcome:
        unused(to, message)
        await self._go("talk")
        return self.opened

    async def talk_line(self, to: str, line: str) -> TalkOutcome:
        unused(to, line)
        await self._go("send")
        return self.line_sent

    async def talk_read(self) -> TalkReading:
        await self._go("talk_read")
        return _reading("inviting")

    async def talk_end(self) -> TalkEnded:
        await self._go("talk_end")
        return self.ended

    async def set_plan(self, text: str) -> None:
        unused(text)
        await self._go("set_plan")

    async def status(self) -> dict[str, object]:
        await self._go("status")
        return {"unread": 0, "wall": None}


def _console(lines: list[object]) -> MagicMock:
    console = MagicMock()
    console.prompt = "you> "
    console.say = MagicMock()
    console.complain = MagicMock()
    console.next = AsyncMock(side_effect=[*lines, None])
    return console


def _talk(link: _Link, console: MagicMock) -> TalkConversation:
    return TalkConversation(
        link=cast("DaemonLink", link),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )


def _complained(console: MagicMock) -> str:
    return " ".join(str(c.args[0]) for c in console.complain.call_args_list)


@pytest.mark.parametrize(
    ("phase", "raises", "typed"),
    [
        ("inviting", {"talk"}, []),  # the first request
        ("inviting", {"talk_read"}, [Tick.IDLE]),  # reading the accept
        ("connected", {"talk_read"}, [Tick.IDLE]),  # reading an arrival
        ("connected", {"send"}, ["a line"]),  # the typed line, after a good open
    ],
)
async def test_a_request_lost_in_flight_ends_the_talk_as_lost(
    phase: str, raises: set[str], typed: list[object]
) -> None:
    link = _Link(phase=phase, raises=raises)
    console = _console(typed)
    talked = await _talk(link, console).run("eric:tty2", "")
    assert talked is False  # biff talk exits 1
    assert "biffd connection lost" in _complained(console)


async def test_a_hangup_biffd_never_acknowledges_is_logged_and_not_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A lost hang-up leaves the exit status alone: biffd resets its side anyway.

    It is not reported as a lost connection, but the user is told the end was
    not confirmed, so a typed line biffd did not report is not silently lost.
    """
    link = _Link(phase="connected", raises={"talk_end"})
    console = _console(["end"])
    with caplog.at_level(logging.WARNING, logger="biff.cli.talk"):
        talked = await _talk(link, console).run("eric:tty2", "")
    assert talked is True  # ended by the user
    assert "could not tell biffd the talk ended" in caplog.text
    complaint = _complained(console)
    assert "biffd connection lost" not in complaint
    assert "could not confirm the talk ended" in complaint
    # talk_read is an MCP tool; a CLI user reads the next biff talk or prompt.
    assert "talk_read" not in complaint
    assert "the next biff talk or the biff prompt" in complaint


async def test_the_repl_prints_a_lost_request_and_keeps_its_prompt() -> None:
    link = _Link(phase="connected", raises={"status"})
    command = MagicMock()
    answer = MagicMock()
    answer.deliver = AsyncMock()
    command.call = AsyncMock(return_value=answer)
    console = _console([])
    session = ReplSession(
        command=cast("DaemonCommand", command),
        link=cast("DaemonLink", link),
        console=console,
    )
    await ReplGuard(console).run(session._command(Call("who", {})))
    assert "connection lost" in _complained(console)


async def test_the_repl_prints_a_lost_command_and_keeps_its_prompt() -> None:
    link = _Link(phase="connected", raises=set())
    command = MagicMock()
    command.call = AsyncMock(side_effect=LOST)
    console = _console([])
    session = ReplSession(
        command=cast("DaemonCommand", command),
        link=cast("DaemonLink", link),
        console=console,
    )
    await ReplGuard(console).run(session._command(Call("who", {})))
    assert "connection lost" in _complained(console)


class _Client:
    """A connection under a real :class:`DaemonLink`: it replies or is lost."""

    raises: set[str]
    asked: list[str]

    def __new__(cls, raises: set[str]) -> Self:
        self = super().__new__(cls)
        self.raises = raises
        self.asked = []
        return self

    async def request(self, method: str, **params: object) -> object:
        self.asked.append(method)
        unused(params)
        if method in self.raises:
            raise LOST
        replies: dict[str, object] = {
            "talk": {
                "data": {
                    "phase": "connected",
                    "peer": "eric:tty2",
                    "notes": [],
                    "joined": True,
                },
                "error": False,
                "text": "ok",
            },
            "talk_end": {
                "data": {"ended": True, "notes": []},
                "error": False,
                "text": "ended",
            },
            "plan": {"data": None, "error": False, "text": ""},
        }
        return replies[method]


async def test_a_plan_the_real_link_cannot_set_never_ends_the_talk() -> None:
    """The link swallows a lost plan write, so the talk runs to its own end."""
    client = _Client({"plan"})
    console = _console(["end"])
    talk = TalkConversation(
        link=DaemonLink(cast("DaemonClient", client)),
        console=console,
        view=TalkView(ReplDisplay()),
        prompt="you> ",
    )
    assert await talk.run("eric:tty2", "") is True
    assert "plan" in client.asked  # it was tried
    assert "talk_end" in client.asked  # and the talk still hung up
    assert _complained(console) == ""  # and the loss of it is not reported as a loss


async def test_a_hangup_biffd_could_not_deliver_is_shown_and_not_a_failure() -> None:
    link = _Link(phase="connected", raises=set())
    link.ended = TalkEnded(
        text="ended locally; the peer may not know", error=True, notes=()
    )
    console = _console(["end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    said = " ".join(str(c.args[0]) for c in console.say.call_args_list)
    assert "ended locally; the peer may not know" in said


async def test_the_shell_exits_when_the_standing_connection_records_a_loss() -> None:
    """The prompt loop itself ends when the pump says biffd is gone."""
    link = _Link(phase="connected", raises=set())
    link.pump = MagicMock(wake=MagicMock())
    link.pump.lost = ""
    console = _console([])

    async def quiet(_wake: object) -> Tick:
        await asyncio.sleep(0)  # a real console yields; a stuck loop must time out
        link.pump.lost = "biffd closed the connection (code 1001)"  # lost meanwhile
        return Tick.IDLE

    console.next = AsyncMock(side_effect=quiet)
    session = ReplSession(
        command=cast("DaemonCommand", MagicMock()),
        link=cast("DaemonLink", link),
        console=console,
    )
    await asyncio.wait_for(session.run({"unread": 0, "wall": None}), timeout=1.0)
    said = " ".join(str(c.args[0]) for c in console.say.call_args_list)
    assert "biffd connection lost" in said


# biffd's text runs over lines and may carry escapes: each line is cleaned and
# its breaks are kept, so its lines never run together.
_MULTI = "biffd said\n\x1b[31mrun: biff doctor"
_SHOWN = "biffd said\n[31mrun: biff doctor"


def _said(console: MagicMock) -> str:
    return "\n".join(str(c.args[0]) for c in console.say.call_args_list if c.args)


def _reply(text: str, *, joined: bool) -> TalkOutcome:
    return TalkOutcome(
        text=text,
        error=True,
        phase="connected" if joined else "idle",
        peer="eric:tty2",
        notes=(),
        joined=joined,
    )


async def test_a_request_lost_in_flight_keeps_biffds_lines() -> None:
    link = _Link(phase="inviting", raises={"talk"})
    link.error = ConnectionLostError(_MULTI)
    console = _console([])
    assert await _talk(link, console).run("eric:tty2", "") is False
    assert _complained(console) == f"biffd connection lost: {_SHOWN}"


@pytest.mark.parametrize("phase", ["inviting", "connected"])
async def test_a_connection_the_pump_lost_keeps_biffds_lines(phase: str) -> None:
    link = _Link(phase=phase, raises=set())
    link.pump.lost = _MULTI
    console = _console([Tick.IDLE])
    assert await _talk(link, console).run("eric:tty2", "") is False
    assert _complained(console) == f"biffd connection lost: {_SHOWN}"


async def test_a_hangup_biffd_never_confirms_keeps_its_lines() -> None:
    link = _Link(phase="connected", raises={"talk_end"})
    link.error = OSError(_MULTI)
    console = _console(["end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    assert _SHOWN in _complained(console)


async def test_a_reply_that_joined_no_talk_keeps_its_lines() -> None:
    link = _Link(phase="idle", raises=set())
    link.opened = _reply(_MULTI, joined=False)
    console = _console([])
    assert await _talk(link, console).run("eric:tty2", "") is False
    assert _SHOWN in _said(console)


async def test_a_joined_reply_that_is_an_error_keeps_its_lines() -> None:
    link = _Link(phase="connected", raises=set())
    link.opened = _reply(_MULTI, joined=True)
    console = _console(["end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    assert _SHOWN in _said(console)


async def test_the_notes_of_a_joined_talk_keep_their_lines() -> None:
    link = _Link(phase="connected", raises=set())
    link.opened = TalkOutcome(
        text="ok",
        error=False,
        phase="connected",
        peer="eric:tty2",
        notes=(_MULTI,),
        joined=True,
    )
    console = _console(["end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    assert _SHOWN in _said(console)


async def test_a_refused_line_keeps_biffds_lines() -> None:
    link = _Link(phase="connected", raises=set())
    link.line_sent = _reply(_MULTI, joined=True)
    console = _console(["a line", "end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    assert _SHOWN in _said(console)


async def test_a_hangup_biffd_reports_failed_keeps_its_lines() -> None:
    link = _Link(phase="connected", raises=set())
    link.ended = TalkEnded(text=_MULTI, error=True, notes=())
    console = _console(["end"])
    assert await _talk(link, console).run("eric:tty2", "") is True
    assert _SHOWN in _said(console)
