"""The production paths that reach the channel emitter, with a real emitter.

Each test drives a real call site and asserts that the emitter acted, so deleting
the call leaves a test red (``docs/specs/notification.tex``, "What the implementation
owes").
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.server import channel
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.channel import ChannelLink
from biff.server.channel_emitter import ChannelEmitter
from biff.server.channel_handshake import ChannelHandshake
from biff.server.daemon_arrivals import DaemonArrivals, DaemonGate
from biff.server.handshake_delivery import HandshakeDelivery
from biff.server.state import ServerState
from biff.wire.models import BiffConfig
from tests._arrivals import QUIET_ARRIVALS
from tests._state import create_state
from tests._unused import unused
from tests.test_channel_emitter import _Sink

if TYPE_CHECKING:
    from pathlib import Path

_DEADLINE = 15.0


@dataclass
class _Wired:
    state: ServerState
    sink: _Sink
    link: ChannelLink
    arrivals: DaemonArrivals


@pytest.fixture(autouse=True)
def _short_send_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(channel, "CHANNEL_SEND_TIMEOUT", 0.05)


def _wire(state: ServerState) -> _Wired:
    arrivals = DaemonArrivals()
    arrivals.refresh(ArrivalsSnapshot.of(QUIET_ARRIVALS))
    emitter = ChannelEmitter(
        lambda: None,
        arrivals=arrivals,
        gate=DaemonGate(arrivals),
        tuning=ChannelEmitter.Tuning(check=state.channel_check),
    )
    object.__setattr__(state, "emitter", emitter)
    sink = _Sink()
    link = ChannelLink()
    link.observe(sink)
    emitter.serve(link)
    emitter.initialized()
    return _Wired(state, sink, link, arrivals)


@pytest.fixture
def wired(tmp_path: Path) -> _Wired:
    unused(tmp_path)
    state = create_state(
        BiffConfig(user="kai", repo_name="_test-wiring"),
        tty="tty1",
    )
    return _wire(state)


class TestSecondInitializeWithADebt:
    async def test_a_second_initialize_holds_events_until_initialized(
        self, wired: _Wired
    ) -> None:
        """O1: ``initialize`` again, session captured, a tool-list change owed."""
        state = wired.state
        session = MagicMock(
            protocol_version="2025-06-18", send_tool_list_changed=AsyncMock()
        )
        await HandshakeDelivery.for_process().capture_session(session)
        HandshakeDelivery.for_process()._pending_notify = True
        wired.arrivals.refresh(
            ArrivalsSnapshot.of({**QUIET_ARRIVALS, "mark": 1, "unread": 1})
        )
        on_request, on_notify = AsyncMock(return_value={}), AsyncMock()
        request, notify = ChannelHandshake.watch(state.emitter, on_request, on_notify)

        await request(MagicMock(), "initialize", {})
        await HandshakeDelivery.for_process().capture_session(session)
        await state.emitter.check()
        assert wired.sink.frames == []

        await notify(MagicMock(), "notifications/initialized", None)
        await state.emitter.check()
        assert len(wired.sink.frames) == 1


class TestWatchOrder:
    async def test_initialize_closes_the_gate_before_the_runner_answers(self) -> None:
        order: list[str] = []
        emitter = MagicMock()
        emitter.initializing.side_effect = lambda: order.append("gate")

        async def runner(*_args: object) -> dict[str, object]:
            order.append("runner")
            return {}

        on_request = AsyncMock(side_effect=runner)
        request, _ = ChannelHandshake.watch(emitter, on_request, AsyncMock())

        await request(MagicMock(), "initialize", {})

        assert order == ["gate", "runner"]

    async def test_initialized_opens_the_gate_after_the_runner_has_it(self) -> None:
        order: list[str] = []
        emitter = MagicMock()
        emitter.initialized.side_effect = lambda: order.append("gate")

        async def runner(*_args: object) -> None:
            order.append("runner")

        on_notify = AsyncMock(side_effect=runner)
        _, notify = ChannelHandshake.watch(emitter, AsyncMock(), on_notify)

        await notify(MagicMock(), "notifications/initialized", None)

        assert order == ["runner", "gate"]


class TestWatchTypes:
    def test_the_wrapped_callbacks_use_exact_types(self) -> None:
        request, notify = ChannelHandshake.watch(MagicMock(), AsyncMock(), AsyncMock())

        for fn in (request, notify):
            assert "Any" not in repr(fn.__annotations__)
