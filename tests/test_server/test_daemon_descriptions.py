"""DaemonDescriptions shows biffd's snapshots in order, and asks no relay."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, ClassVar, cast

import pytest

from biff.client.connection import ClientIdentity, DaemonClient
from biff.models import BiffConfig, WallPost
from biff.server.app import create_server
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.talk_description import TALK_BASE_DESCRIPTION
from biff.server.wall_description import WALL_BASE_DESCRIPTION
from biff.unread import read_session_unread
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.server.daemon_descriptions import DaemonDescriptions
    from biff.server.mcp_link import Reply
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
        # The server the product serves: biffd's tools, and the descriptions
        # that show biffd's snapshots on them.
        self.shown: DaemonDescriptions = McpAssembly.answer_from(
            link, self.server, self.state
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

    assert '[WALL] "freeze"' in shown


_OLD_BIFFD_REPLY: dict[str, object] = {
    "mark": 4,
    "unread": 2,
    "wall": None,
    "invites": [],
    "talk_pending": 0,
}


async def test_a_reply_from_an_older_biffd_degrades_to_no_plan_and_an_idle_talk(
    rig: _Rig,
) -> None:
    """An older biffd sends neither ``plan`` nor the talk standing: show the rest."""
    snapshot = ArrivalsSnapshot.of(_OLD_BIFFD_REPLY)

    await rig.shown.show(snapshot, rig.shown.ticket())
    shown = read_session_unread(rig.unread)

    assert shown is not None
    assert (shown.count, shown.plan, await rig.said("talk")) == (
        2,
        "",
        TALK_BASE_DESCRIPTION,
    )


class _Reply:
    """What biffd answers ``arrivals`` once the invite has expired."""

    data: ClassVar[dict[str, object]] = {**_OLD_BIFFD_REPLY, "unread": 0}


async def test_an_invite_that_expired_stops_showing_without_another_event(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def expired(_self: DaemonCalls, _method: str) -> Reply:
        return cast("Reply", _Reply())

    monkeypatch.setattr("biff.server.invite_clock.PENDING_INVITE_TTL", 0.2)
    monkeypatch.setattr(DaemonCalls, "look", expired)
    snapshot = _snapshot(invites=[{"from": "eric", "tty": "tty1"}])

    await rig.shown.show(snapshot, rig.shown.ticket())
    shown = await rig.said("talk")

    async with asyncio.timeout(3):
        while await rig.said("talk") != TALK_BASE_DESCRIPTION:
            await asyncio.sleep(0.05)
    assert shown.startswith('[TALK] "eric" wants to talk')


def test_a_reply_with_fields_this_client_does_not_know_is_read() -> None:
    reply = {**_OLD_BIFFD_REPLY, "plan": "p", "phase": "idle", "future_field": 1}

    assert ArrivalsSnapshot.of(reply).unread == 2
