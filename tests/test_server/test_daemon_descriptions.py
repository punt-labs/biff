"""DaemonDescriptions shows biffd's snapshots in order, and asks no relay."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from biff.client.connection import ClientIdentity, DaemonClient
from biff.models import BiffConfig, WallPost
from biff.server.app import create_server
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.daemon_descriptions import DaemonDescriptions
from biff.server.mcp_link import McpLink
from biff.server.tools._descriptions import TALK_BASE_DESCRIPTION
from biff.server.tools.wall import WALL_BASE_DESCRIPTION
from biff.unread import read_session_unread
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.server.state import ServerState


async def _no_biffd(_identity: ClientIdentity) -> DaemonClient:
    msg = "these tests never reach biffd"
    raise AssertionError(msg)


def _snapshot(**fields: object) -> ArrivalsSnapshot:
    base: dict[str, object] = {
        "mark": 0,
        "unread": 0,
        "wall": None,
        "invites": [],
        "talk_pending": 0,
        "talk_lines": 0,
    }
    return ArrivalsSnapshot.of({**base, **fields})


class _Rig:
    def __init__(self, tmp_path: Path) -> None:
        self.unread = tmp_path / "unread.json"
        self.state: ServerState = create_state(
            BiffConfig(user="kai", repo_name="_test-shown"),
            tmp_path / "data",
            unread_path=self.unread,
            served_by_biffd=True,
        )
        self.server: FastMCP[ServerState] = create_server(self.state)
        link = McpLink(user="kai", cwd="/w", connect=_no_biffd)
        self.shown = DaemonDescriptions(
            self.server, self.state, DaemonCalls(self.state, link)
        )

    async def said(self, tool: str) -> str:
        found = await self.server.get_tool(tool)
        assert found is not None
        return found.description or ""


def _silent(*_args: object, **_kwargs: object) -> None:
    """Stand in for vox, which a test must not start."""


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    monkeypatch.setattr("biff.integration.vox.speak_fire_and_forget", _silent)
    return _Rig(tmp_path)


async def test_a_snapshot_asked_for_earlier_than_one_shown_is_dropped(
    rig: _Rig,
) -> None:
    first, second = rig.shown.ticket(), rig.shown.ticket()

    await rig.shown.show(_snapshot(unread=3), second)
    await rig.shown.show(_snapshot(unread=1), first)  # answered after the newer one

    assert "(3 unread)" in await rig.said("read_messages")


async def test_the_status_file_carries_the_count_the_mesg_and_the_plan(
    rig: _Rig,
) -> None:
    await rig.shown.show(
        _snapshot(unread=2, mesg=False, plan="fixing the poller"), rig.shown.ticket()
    )

    shown = read_session_unread(rig.unread)

    assert shown is not None
    assert (shown.count, shown.biff_enabled, shown.plan) == (
        2,
        False,
        "fixing the poller",
    )


async def test_a_conversation_in_progress_names_its_partner(rig: _Rig) -> None:
    await rig.shown.show(
        _snapshot(phase="connected", partner="eric", partner_tty="tty3"),
        rig.shown.ticket(),
    )

    assert "connected to eric — talk eric:tty3" in await rig.said("talk")


async def test_unheard_lines_and_nothing_at_all(rig: _Rig) -> None:
    await rig.shown.show(_snapshot(talk_lines=2), rig.shown.ticket())
    lines = await rig.said("talk")
    await rig.shown.show(_snapshot(), rig.shown.ticket())

    assert ("2 new messages" in lines, await rig.said("talk")) == (
        True,
        TALK_BASE_DESCRIPTION,
    )


async def test_a_wall_is_cleared_from_the_description_when_it_expires(
    rig: _Rig,
) -> None:
    wall = WallPost(
        text="freeze",
        from_user="eric",
        from_tty="tty1",
        expires_at=datetime.now(UTC) + timedelta(seconds=0.3),
    )
    await rig.shown.show(
        _snapshot(wall=wall.model_dump(mode="json")), rig.shown.ticket()
    )
    shown = await rig.said("wall")

    async with asyncio.timeout(3):
        while await rig.said("wall") != WALL_BASE_DESCRIPTION:
            await asyncio.sleep(0.05)

    assert "[WALL] freeze" in shown
