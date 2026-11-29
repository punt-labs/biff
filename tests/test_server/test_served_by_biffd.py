"""A server whose session biffd holds registers, heartbeats and releases nothing."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.server.app import create_server
from biff.server.state import ServerState
from biff.session_registry import register_session
from biff.session_routing import SessionRouting
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-biffd"),
        tmp_path / "data",
        relay=LocalRelay(tmp_path / "data"),  # stands in for the rows biffd writes
        hostname="h",
        pwd="/p",
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
    )


async def _biffd_registers(state: ServerState, session_id: str) -> str:
    """Write the row biffd writes for *session_id*, and return its key."""
    routing = SessionRouting(session_id)
    await register_session(
        state.relay,
        "kai",
        routing.routing_id,
        display_name="",
        kind="human",
        hostname="h",
        pwd="/p",
        repo="_test-biffd",
    )
    return routing.session_key("kai")


async def test_calls_and_a_repoint_leave_the_rows_biffd_wrote(
    state: ServerState, tmp_path: Path
) -> None:
    async def accepts() -> str:
        return "tty1"

    object.__setattr__(state, "biffd_tty_name", accepts)
    first = await _biffd_registers(state, "sess-1")
    second = await _biffd_registers(state, "sess-2")

    async with StampedClient(
        FastMCPTransport(create_server(state)), caller=caller_for("sess-1")
    ) as client:
        await client.call_tool("who", {})
        await client.call_tool("who", {"_caller": caller_for("sess-2")})

    keys = {f"{s.user}:{s.tty}" for s in await state.relay.get_sessions()}
    logouts = [e for e in await state.relay.get_wtmp() if e.event == "logout"]
    assert (state.bound_session_id, keys, logouts) == (
        "sess-2",
        {first, second},
        [],
    )
