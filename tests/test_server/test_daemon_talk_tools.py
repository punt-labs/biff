"""The talk tools biffd answers: a reply is never lost, and a listen waits for news."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, cast

import pytest
from fastmcp.exceptions import ToolError

from biff.commands.talk_read import TalkReadout
from biff.line_notes import LineNotes
from biff.server.daemon_talk_tools import DaemonTalkTools
from biff.server.mcp_link import Reply
from biff.unreadable_reply import UnreadableReplyError
from tests._reading import QUIET_READING

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from fastmcp import FastMCP
    from pydantic import JsonValue

    from biff.server.daemon_descriptions import DaemonDescriptions
    from biff.server.state import ServerState


class _Descriptions:
    """biffd's answers, and a description refresh that is always cut off."""

    replies: dict[str, Reply]
    asked: list[str]
    refreshed: int

    def __new__(cls, replies: dict[str, Reply]) -> Self:
        self = super().__new__(cls)
        self.replies = replies
        self.asked = []
        self.refreshed = 0
        return self

    async def ask(self, method: str, **_params: object) -> Reply:
        self.asked.append(method)
        return self.replies[method]

    async def refresh(self) -> None:
        raise asyncio.CancelledError

    def run_later(self, work: Coroutine[object, object, None]) -> None:
        work.close()  # the refresh is cut off before it starts
        self.refreshed += 1


def _tools(replies: dict[str, Reply]) -> tuple[DaemonTalkTools, _Descriptions]:
    shown = _Descriptions(replies)
    tools = DaemonTalkTools(
        cast("FastMCP[ServerState]", object()),
        cast("ServerState", object()),
        cast("DaemonDescriptions", shown),
    )
    return tools, shown


def _reading(text: str, **changed: JsonValue) -> Reply:
    return Reply(text=text, data={**QUIET_READING, **changed}, error=False)


_HEARD = _reading('▶ "eric:tty2": you there?', lines=['▶ "eric:tty2": you there?'])


@pytest.mark.parametrize("tool", ["talk", "talk_read", "talk_listen", "talk_end"])
async def test_a_reply_is_returned_though_its_refresh_is_cut_off(tool: str) -> None:
    """biffd took the lines and reports into the reply; returning it must not wait."""
    ended = Reply(text="Talk ended. first line went", data={"notes": []}, error=False)
    sent = Reply(text="Sent to eric:tty2: hi", data={"notes": []}, error=False)
    tools, shown = _tools({"talk": sent, "talk_read": _HEARD, "talk_end": ended})
    calls = {
        "talk": lambda: tools.talk("@eric:tty2", "hi"),
        "talk_read": tools.talk_read,
        "talk_listen": lambda: tools.talk_listen(1),
        "talk_end": tools.talk_end,
    }
    expected = {"talk": sent, "talk_read": _HEARD, "talk_listen": _HEARD}
    assert await calls[tool]() == expected.get(tool, ended).text
    assert shown.refreshed == 1


async def test_a_listen_waits_while_a_first_line_is_only_still_owed() -> None:
    """A line still owed is where the talk stands, not news: listening waits."""
    owed = _reading(
        f"{TalkReadout.NO_ACTIVITY}\n"
        f"{LineNotes.for_agent().waiting('hi', 'eric:tty2')}",
        phase="connected",
        peer="eric:tty2",
        waiting=["hi"],
    )
    tools, shown = _tools({"talk_read": owed})
    await tools.talk_listen(1)
    assert len(shown.asked) > 1


async def test_a_listen_returns_at_once_on_a_report_it_took() -> None:
    went = _reading(
        "No pending talk activity.\nYour line went to eric:tty2: hi",
        phase="connected",
        peer="eric:tty2",
        reports=[{"line": "hi", "partner": "eric:tty2", "outcome": "sent"}],
    )
    tools, shown = _tools({"talk_read": went})
    assert "went to eric:tty2" in await tools.talk_listen(30)
    assert shown.asked == ["talk_read"]


@pytest.mark.parametrize("missing", ["data", "error", "text"])
def test_a_reply_missing_a_field_biffd_always_sends_is_refused(missing: str) -> None:
    whole: dict[str, JsonValue] = {"data": None, "error": False, "text": "ok"}
    del whole[missing]
    with pytest.raises(UnreadableReplyError):
        Reply.parse(whole)


def test_a_reply_without_more_has_no_mail_left() -> None:
    assert Reply.parse({"data": None, "error": False, "text": "ok"}).more == 0


def test_a_reply_with_a_field_biffd_never_sends_is_refused() -> None:
    whole: dict[str, JsonValue] = {"data": None, "error": False, "text": "ok", "x": 1}
    with pytest.raises(UnreadableReplyError, match="biff daemon restart"):
        Reply.parse(whole)


async def test_a_listen_refuses_a_reading_it_cannot_read() -> None:
    """The person is told what to run, not handed a bare validation trace.

    biffd took what it read all the same, so the descriptions are refreshed:
    a stale ``[TALK]`` marker would send the agent to read nothing.
    """
    garbled = Reply(text="?", data={"lines": []}, error=False)
    tools, shown = _tools({"talk_read": garbled})
    with pytest.raises(ToolError, match="biff daemon restart"):
        await tools.talk_listen(1)
    assert shown.refreshed == 1


async def test_a_reading_it_cannot_read_still_shows_the_lines_biffd_took() -> None:
    """biffd drained the partner's lines into the text; the refusal carries them."""
    line = '▶ "eric:tty2": deploy is blocked'
    garbled = Reply(text=line, data={"lines": [line]}, error=False)
    tools, _ = _tools({"talk_read": garbled})
    with pytest.raises(ToolError) as caught:
        await tools.talk_listen(1)
    assert "biff daemon restart" in str(caught.value)
    assert line in str(caught.value)
