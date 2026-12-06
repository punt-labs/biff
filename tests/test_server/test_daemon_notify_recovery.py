"""A description biffd changed reaches the client even when a notification is lost.

The handshake client learns of a changed description only from a
``tools/list_changed`` notification.  A change made before ``initialize``, or
one whose send failed, is owed until a reconnect, a tool call, or a later send
delivers it (notification.tex, notification-race.tex).
"""

from __future__ import annotations

import asyncio
import contextvars
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest
from fastmcp.server.context import _current_context
from mcp.server.session import ServerSession

from biff.server import handshake_delivery
from biff.server.handshake_delivery import HandshakeDelivery
from biff.server.process_session import PROCESS_SESSION
from biff.server.wall_description import WALL_BASE_DESCRIPTION
from tests.test_server.test_daemon_descriptions import _Rig, _silent, _snapshot

if TYPE_CHECKING:
    from fastmcp.server.context import Context


def _delivery() -> HandshakeDelivery:
    """The process's debt; each test starts with a fresh one."""
    return PROCESS_SESSION.handshake_delivery


@pytest.fixture
def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> _Rig:
    monkeypatch.setattr("biff.integration.vox.speak_fire_and_forget", _silent)
    return _Rig(tmp_path)


async def _arrive(rig: _Rig, unread: int) -> None:
    """Show what biffd reports: *unread* messages waiting."""
    await rig.shown.show(_snapshot(unread=unread), rig.shown.ticket())


def _session(*, fails: bool = False, version: str = "2025-11-25") -> MagicMock:
    session = MagicMock(spec=ServerSession, protocol_version=version)
    session.send_tool_list_changed = AsyncMock(
        side_effect=anyio.ClosedResourceError("transport closed") if fails else None
    )
    return session


def _dropped() -> MagicMock:
    """Install a session whose sends fail, as a client transport that died."""
    dying = _session(fails=True)
    _delivery()._session = dying
    return dying


class _InRequest:
    """A request context whose notifications are recorded."""

    def __init__(self) -> None:
        self.sent: list[object] = []
        self.session = SimpleNamespace(protocol_version="2025-11-25")

    async def send_notification(self, notification: object) -> None:
        self.sent.append(notification)


def _in_request(monkeypatch: pytest.MonkeyPatch) -> _InRequest:
    context = _InRequest()
    monkeypatch.setattr("fastmcp.server.dependencies.get_context", lambda: context)
    return context


class TestBeforeInitialize:
    async def test_a_change_before_initialize_is_sent_when_it_arrives(
        self, rig: _Rig
    ) -> None:
        await _arrive(rig, 1)
        assert "1 unread" in await rig.said("read_messages")

        session = _session()
        await _delivery().capture_session(session)

        session.send_tool_list_changed.assert_awaited_once()

    async def test_a_modern_session_does_not_take_the_handshake_debt(
        self, rig: _Rig
    ) -> None:
        await _arrive(rig, 1)

        modern, legacy = _session(version="2026-07-28"), _session()
        await _delivery().capture_session(modern)
        await _delivery().capture_session(legacy)

        modern.send_tool_list_changed.assert_not_awaited()
        legacy.send_tool_list_changed.assert_awaited_once()

    @pytest.mark.parametrize("stall", [False, True])
    async def test_a_failed_bus_does_not_stop_the_handshake_alert(
        self, rig: _Rig, monkeypatch: pytest.MonkeyPatch, *, stall: bool
    ) -> None:
        async def fail_publish(_event: object) -> None:
            if stall:
                await asyncio.Event().wait()
            raise RuntimeError("bus unavailable")

        monkeypatch.setattr(handshake_delivery, "_NOTIFY_SEND_TIMEOUT", 0.05)
        monkeypatch.setattr(rig.state.tool_events, "publish", fail_publish)
        session = _session()
        await _delivery().capture_session(session)

        await asyncio.wait_for(_arrive(rig, 1), timeout=1)

        session.send_tool_list_changed.assert_awaited_once()

    async def test_an_unchanged_description_sends_nothing_again(
        self, rig: _Rig
    ) -> None:
        await _arrive(rig, 1)
        session = _session()
        await _delivery().capture_session(session)
        session.send_tool_list_changed.reset_mock()

        await _arrive(rig, 1)

        session.send_tool_list_changed.assert_not_awaited()

    async def test_nothing_changed_before_initialize_sends_nothing(
        self, rig: _Rig
    ) -> None:
        await _arrive(rig, 0)
        assert await rig.said("wall") == WALL_BASE_DESCRIPTION

        session = _session()
        await _delivery().capture_session(session)

        session.send_tool_list_changed.assert_not_awaited()

    async def test_a_failed_flush_on_initialize_stays_owed(self, rig: _Rig) -> None:
        await _arrive(rig, 1)

        await _delivery().capture_session(_session(fails=True))

        assert (_delivery()._session, _delivery()._pending_notify) == (None, True)


class TestAfterADrop:
    async def test_a_reconnect_delivers_the_drop(self, rig: _Rig) -> None:
        dying = _dropped()
        await _arrive(rig, 1)
        dying.send_tool_list_changed.assert_awaited_once()
        # A recorded drop always clears the dead session.
        assert (_delivery()._session, _delivery()._pending_notify) == (None, True)

        reconnected = _session()
        await _delivery().capture_session(reconnected)

        reconnected.send_tool_list_changed.assert_awaited_once()
        assert not _delivery()._pending_notify

    async def test_a_tool_call_delivers_the_drop(
        self, rig: _Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _dropped()
        await _arrive(rig, 1)
        context = _in_request(monkeypatch)

        await _delivery().notify()

        assert (len(context.sent), _delivery()._pending_notify) == (1, False)

    async def test_a_later_send_that_succeeds_delivers_the_drop(
        self, rig: _Rig
    ) -> None:
        _dropped()
        await _arrive(rig, 1)
        recovered = _session()
        _delivery()._session = recovered

        await _delivery().notify()

        recovered.send_tool_list_changed.assert_awaited_once()
        assert not _delivery()._pending_notify

    async def test_a_tool_call_with_a_debt_sends_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        context = _in_request(monkeypatch)
        _delivery()._pending_notify = True

        await _delivery().notify()

        assert (len(context.sent), _delivery()._pending_notify) == (1, False)

    async def test_an_unchanged_show_leaves_the_drop_owed(self, rig: _Rig) -> None:
        dying = _dropped()
        await _arrive(rig, 1)
        dying.send_tool_list_changed.reset_mock()

        await _arrive(rig, 1)

        dying.send_tool_list_changed.assert_not_awaited()
        assert _delivery()._pending_notify

    async def test_a_real_change_in_a_tool_call_delivers_the_drop(
        self, rig: _Rig, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _dropped()
        await _arrive(rig, 1)
        context = _in_request(monkeypatch)

        await _arrive(rig, 0)  # the mail was read

        assert (len(context.sent), _delivery()._pending_notify) == (1, False)

    async def test_a_drop_during_a_tool_calls_send_is_not_erased(
        self, rig: _Rig
    ) -> None:
        """A send that began first and finishes last must not clear a later drop."""
        started, release = asyncio.Event(), asyncio.Event()

        class _Slow:
            # The session the tool call leaves behind is itself dead.
            session = _session(fails=True)

            async def send_notification(self, _notification: object) -> None:
                started.set()
                await release.wait()

        in_request = contextvars.copy_context()
        in_request.run(_current_context.set, cast("Context", _Slow()))
        tool_call = asyncio.create_task(_delivery().notify(), context=in_request)
        await started.wait()  # the tool call's send holds the lock

        _dropped()
        arrival = asyncio.create_task(_arrive(rig, 1))
        for _ in range(50):  # every chance to finish, were it not held
            await asyncio.sleep(0)
            if arrival.done():
                break

        release.set()
        await tool_call
        await arrival

        assert (_delivery()._session, _delivery()._pending_notify) == (None, True)
