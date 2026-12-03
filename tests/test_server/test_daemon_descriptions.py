"""DaemonDescriptions shows biffd's snapshots in order, and asks no relay."""

from __future__ import annotations

import asyncio
import inspect
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, ClassVar, cast

import pytest

from biff.client.connection import ClientIdentity, DaemonClient
from biff.models import BiffConfig, WallPost
from biff.server.app import create_server
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.daemon_descriptions import DaemonDescriptions
from biff.server.mcp_link import McpLink
from biff.server.process_session import PROCESS_SESSION
from biff.server.talk_description import TALK_BASE_DESCRIPTION
from biff.server.wall_description import WALL_BASE_DESCRIPTION
from biff.unread import read_session_unread
from tests._arrivals import QUIET_ARRIVALS
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.server.mcp_link import Reply
    from biff.server.state import ServerState


async def _no_biffd(_identity: ClientIdentity) -> DaemonClient:
    msg = "these tests never reach biffd"
    raise AssertionError(msg)


def _snapshot(**fields: object) -> ArrivalsSnapshot:
    return ArrivalsSnapshot.of({**QUIET_ARRIVALS, **fields})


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
        self.shown = DaemonDescriptions(self.server, self.state, link)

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


@pytest.mark.parametrize("missing", sorted(QUIET_ARRIVALS))
def test_a_reply_missing_a_field_biffd_always_sends_is_refused(missing: str) -> None:
    reply = {k: v for k, v in QUIET_ARRIVALS.items() if k != missing}

    with pytest.raises(ValueError, match=f"{missing} is missing"):
        ArrivalsSnapshot.of(reply)


class _Reply:
    """What biffd answers ``arrivals`` once the invite has expired."""

    data: ClassVar[dict[str, object]] = QUIET_ARRIVALS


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
    reply = {**QUIET_ARRIVALS, "unread": 2, "future_field": 1}

    assert ArrivalsSnapshot.of(reply).unread == 2


async def test_a_closed_link_starts_no_background_work(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Close means nothing more is drawn: a late tool reply asks biffd nothing."""
    asked: list[str] = []

    async def refresh(_self: DaemonDescriptions) -> None:
        asked.append("arrivals")

    monkeypatch.setattr(DaemonDescriptions, "refresh", refresh)
    rig.shown.run_later(rig.shown.refresh())
    await asyncio.sleep(0)
    assert asked == ["arrivals"]  # open: the refresh runs
    rig.shown.close()
    rig.shown.run_later(rig.shown.refresh())
    await asyncio.sleep(0)
    assert asked == ["arrivals"]


_REQUEST: ContextVar[object] = ContextVar("request")


async def test_work_run_later_still_remembers_the_client_that_called(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A talk tool refreshes in the background; its caller is still kept.

    A client of the legacy handshake is told of a changed description only on
    the session a tool call showed, so deferring the refresh must not lose it.
    """
    caller = object()
    kept: list[object] = []

    def get_context() -> SimpleNamespace:
        session = _REQUEST.get(None)
        if session is None:
            msg = "No active context found."
            raise RuntimeError(msg)
        return SimpleNamespace(session=session)

    async def capture(session: object) -> None:
        kept.append(session)

    async def nothing() -> None:
        return None

    monkeypatch.setattr("biff.server.daemon_descriptions.get_context", get_context)
    monkeypatch.setattr(PROCESS_SESSION.handshake_delivery, "capture_session", capture)
    _REQUEST.set(caller)
    rig.shown.run_later(nothing())
    for _ in range(3):
        await asyncio.sleep(0)
    assert kept == [caller]


async def test_work_a_close_cancels_before_it_starts_is_closed(rig: _Rig) -> None:
    """run_later, then close in the same turn: the work never runs, and is closed."""

    async def nothing() -> None:
        return None

    work = nothing()
    rig.shown.run_later(work)
    rig.shown.close()
    for _ in range(3):
        await asyncio.sleep(0)
    assert inspect.getcoroutinestate(work) == inspect.CORO_CLOSED
