"""The in-process poller's channel-mode behavior; it goes with the poller."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import anyio
import pytest
from mcp.server.session import ServerSession
from mcp.shared.message import SessionMessage
from typer.testing import CliRunner

from biff.models import Message
from biff.server import channel, handshake_delivery
from biff.server.app import create_server
from biff.server.channel import (
    ChannelLink,
)
from biff.server.process_session import PROCESS_SESSION
from biff.server.state import ServerState
from biff.server.tools import _descriptions
from biff.server.tools._descriptions import (
    _InboxPokeGate,
    poll_inbox,
    refresh_read_messages,
)
from tests._session_reset import reset_session

if TYPE_CHECKING:
    from collections.abc import Generator


runner = CliRunner()

_KAI_SESSION = "kai:tty1"


@pytest.fixture(autouse=True)
def _fresh_delivery(monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    reset_session()
    monkeypatch.setattr(handshake_delivery, "_NOTIFY_SEND_TIMEOUT", 0.05)
    yield
    reset_session()


def _state_with_counting_relay(state: ServerState) -> tuple[AsyncMock, AsyncMock]:
    unread = AsyncMock(return_value=MagicMock(count=0))
    wall = AsyncMock(return_value=None)
    state.relay.get_unread_summary = unread  # type: ignore[method-assign]
    state.relay.get_wall = wall  # type: ignore[method-assign]
    return unread, wall


class TestAFailingFlushDoesNotSkipTheTick:
    async def test_the_rest_of_the_iteration_runs_and_the_bug_is_logged_once(
        self,
        state: ServerState,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        delivery = PROCESS_SESSION.handshake_delivery
        link = ChannelLink()
        link.observe(anyio.create_memory_object_stream[SessionMessage](1)[0])
        delivery.serve_single_connection(link)
        broken = MagicMock(spec=ServerSession, protocol_version="2025-11-25")
        broken.send_tool_list_changed = AsyncMock(side_effect=TypeError("bug"))
        await delivery.capture_session(broken)
        delivery._pending_notify = True
        monkeypatch.setattr(channel, "CHANNEL_BACKOFF", 0.0)
        unread, wall = _state_with_counting_relay(state)

        with caplog.at_level(logging.WARNING):
            task = asyncio.create_task(poll_inbox(create_server(state), state))
            for _ in range(8):  # arrivals wake the poller; no timer does
                state.wake.wake()
                await asyncio.sleep(0.05)
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        assert unread.await_count >= 3
        assert wall.await_count >= 3
        assert [r.levelno for r in caplog.records] == [logging.ERROR]

    async def test_an_unexpected_tick_failure_is_a_latched_warning(
        self,
        state: ServerState,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        async def broken(*_args: object, **_kwargs: object) -> None:
            msg = "tick bug"
            raise RuntimeError(msg)

        monkeypatch.setattr(_descriptions, "_active_tick", broken)
        gate = _InboxPokeGate()
        with caplog.at_level(logging.WARNING):
            for _ in range(3):
                await _descriptions._safe_tick(
                    create_server(state), state, _descriptions._Seen(), gate=gate
                )

        assert [r.levelno for r in caplog.records] == [logging.ERROR]


class TestRefreshNeverFailsTheCallersResult:
    async def test_a_code_bug_in_the_notify_does_not_fail_the_refresh(
        self, state: ServerState
    ) -> None:
        await state.relay.deliver(
            Message(from_user="eric", to_user=_KAI_SESSION, body="hi")
        )
        delivery = PROCESS_SESSION.handshake_delivery
        broken = MagicMock(spec=ServerSession, protocol_version="2025-11-25")
        broken.send_tool_list_changed = AsyncMock(side_effect=TypeError("bug"))
        await delivery.capture_session(broken)

        assert await refresh_read_messages(create_server(state), state)
        assert delivery._pending_notify


class TestOwedDebtIsRetriedOnEveryWake:
    async def test_a_timeout_wake_with_no_tick_still_flushes(
        self, state: ServerState, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        delivery = PROCESS_SESSION.handshake_delivery
        link = ChannelLink()
        link.observe(anyio.create_memory_object_stream[SessionMessage](1)[0])
        delivery.serve_single_connection(link)
        session = MagicMock(spec=ServerSession, protocol_version="2025-11-25")
        session.send_tool_list_changed = AsyncMock()
        await delivery.capture_session(session)
        monkeypatch.setattr(channel, "CHANNEL_BACKOFF", 0.6)

        async def settle(
            _mcp: object,
            _state: object,
            seen: _descriptions._Seen,
            *,
            gate: _InboxPokeGate,
            due: bool = False,
        ) -> _descriptions._Seen:
            gate.claim()  # a pass that succeeded
            return seen

        ticks = AsyncMock(side_effect=settle)
        monkeypatch.setattr(_descriptions, "_safe_tick", ticks)
        task = asyncio.create_task(poll_inbox(create_server(state), state))
        await asyncio.sleep(0.3)  # the first pass is over; nothing else will wake it
        link.failed("send", TimeoutError())  # back-off starts
        delivery._pending_notify = True
        state.wake.wake()  # as a tool call that leaves a debt does
        await asyncio.sleep(0.2)  # that wake's own pass runs
        assert delivery.seconds_until_retry() is not None  # inside the back-off
        before = ticks.await_count
        await asyncio.sleep(0.8)
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

        assert delivery.seconds_until_retry() is None  # the debt is paid
        assert ticks.await_count == before  # the back-off's wake ran no tick
