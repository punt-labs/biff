"""A daemon-held MCP client that idles still sees what changes, and loses nothing.

These run over a real biffd on a local relay, the channel feed and the display of a
held server, and the real ``McpLink`` between them.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.server.mcp_assembly import McpAssembly
from biff.server.talk_description import TALK_BASE_DESCRIPTION
from biff.server.wall_description import WALL_BASE_DESCRIPTION
from biff.session_routing import SessionRouting
from biff.testing import NotificationTracker
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state
from tests.test_daemon.test_mcp_daemon_tools import (
    REPO,
    _local,  # pyright: ignore[reportPrivateUsage]
    _private_machine,  # noqa: F401  # pyright: ignore[reportUnusedImport,reportPrivateUsage]
    _Rig,  # pyright: ignore[reportPrivateUsage]
    _running,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.server.state import ServerState

_WITHIN = 5.0


@pytest.fixture
async def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Rig]:
    async with _running(tmp_path, monkeypatch, _local) as env:
        yield env


class _Idle:
    """A held MCP server that has made one call and now only waits."""

    def __init__(self, server: FastMCP[ServerState], state: ServerState) -> None:
        self.server, self.state = server, state

    async def said(self, tool: str) -> str:
        found = await self.server.get_tool(tool)
        assert found is not None
        return found.description or ""

    async def until(self, tool: str, text: str, *, absent: bool = False) -> None:
        """Wait until *tool*'s description contains *text* (or no longer does)."""
        try:
            async with asyncio.timeout(_WITHIN):
                while (text in await self.said(tool)) is absent:
                    await asyncio.sleep(0.02)
        except TimeoutError:
            pytest.fail(f"{tool} never settled on {text!r}: {await self.said(tool)!r}")


async def _idle(
    rig: _Rig, tmp_path: Path, tracker: NotificationTracker | None = None
) -> tuple[_Idle, StampedClient]:
    """Start a held server for kai, bind its session with one call, and let it idle."""
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        tmp_path / "held",
        unread_dir=tmp_path / "unread-held",
        served_by_biffd=True,
    )
    link = rig.link("kai")
    feed = McpAssembly.feed_channel_from(link, state)
    server = create_server(state)
    McpAssembly.answer_from(link, server, state)
    extra: dict[str, object] = (
        {} if tracker is None else {"message_handler": tracker, "mode": "legacy"}
    )
    stamped = StampedClient(
        FastMCPTransport(server), caller=caller_for("s-held"), **extra
    )
    await rig.stack.enter_async_context(stamped)
    rig.stack.push_async_callback(feed.close)
    await stamped.call_tool("who", {})
    assert state.bound_session_id == SessionRouting("s-held").session_id
    return _Idle(server, state), stamped


async def test_a_wall_another_session_cleared_leaves_an_idle_client(
    rig: _Rig, tmp_path: Path
) -> None:
    poster = await rig.client("eric")
    await poster.call("wall", message="deploy freeze", duration="1h")
    idle, _ = await _idle(rig, tmp_path)
    await idle.until("wall", "deploy freeze")

    await poster.call("wall", clear=True)

    await idle.until("wall", WALL_BASE_DESCRIPTION[:20])
    assert await idle.said("wall") == WALL_BASE_DESCRIPTION


async def test_mail_read_in_a_terminal_leaves_an_idle_client(
    rig: _Rig, tmp_path: Path
) -> None:
    sender = await rig.client("eric")
    terminal = await rig.client("kai")
    idle, _ = await _idle(rig, tmp_path)
    await sender.call("write", to="kai", message="hello")
    await idle.until("read_messages", "(1 unread)")

    await terminal.call("read_messages")  # another session of kai reads the inbox
    await terminal.call("who")  # its next request is what confirms the read

    await idle.until("read_messages", "unread", absent=True)


async def test_a_mail_arrival_tells_a_legacy_client_to_list_the_tools_again(
    rig: _Rig, tmp_path: Path
) -> None:
    sender = await rig.client("eric")
    tracker = NotificationTracker()
    idle, _ = await _idle(rig, tmp_path, tracker)
    before = tracker.tool_list_changed_count

    await sender.call("write", to="kai", message="hello")

    async with asyncio.timeout(_WITHIN):
        while tracker.tool_list_changed_count == before:
            await asyncio.sleep(0.02)
    assert "(1 unread)" in await idle.said("read_messages")
    assert await idle.said("talk") == TALK_BASE_DESCRIPTION


async def test_a_look_beside_a_pending_read_leaves_the_mail_unconfirmed(
    rig: _Rig, tmp_path: Path
) -> None:
    sender = await rig.client("eric")
    reader = await rig.client("kai")
    await reader.call("tty", name="kaitty")
    await sender.call("write", to="kai:kaitty", message="hello")
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        tmp_path / "pending",
        served_by_biffd=True,
    )
    link = rig.link("kai")
    shown = McpAssembly.answer_from(link, create_server(state), state)
    state.bind(SessionRouting("kai-session"))

    async def nothing() -> None:
        """Run after the mail is confirmed: nothing here."""

    first = await link.read("kai-session", nothing)  # the mail is held, unconfirmed
    await shown.refresh()  # what an invite's timer, or a feed event, does
    await link.close()  # the connection drops before the result is delivered
    again = await rig.link("kai").read("kai-session", nothing)

    assert ("hello" in first.text, "hello" in again.text) == (True, True)


async def test_a_clear_leaves_nothing_of_the_old_session_attached(
    rig: _Rig, tmp_path: Path
) -> None:
    _, stamped = await _idle(rig, tmp_path)

    for session in ("s-b", "s-c", "s-d"):  # /clear, three times
        await stamped.call_tool("who", {"_caller": caller_for(session)})
    await asyncio.sleep(0.3)  # the closes are asked for, not awaited, by the tools

    attached = {s.session_id: s.attached for s in rig.daemon.status().sessions}
    assert [attached.get(sid, 0) for sid in ("s-held", "s-b", "s-c")] == [0, 0, 0]
