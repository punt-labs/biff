"""A server whose session biffd holds registers, heartbeats and releases nothing."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.models import BiffConfig
from biff.server.state import ServerState
from biff.session_registry import register_session
from biff.session_routing import SessionRouting
from biff.testing.caller import caller_for
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

__all__ = ["rig"]


@pytest.fixture
async def kai(rig: DaemonRig, tmp_path: Path) -> DaemonCaller:
    """A client whose server is unbound until its first call, as a server's is."""
    return await rig.client(
        "kai",
        config=BiffConfig(user="kai", repo_name="_test-biffd"),
        hostname="h",
        pwd="/p",
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
        bound=False,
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
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    state = kai.state

    async def accepts() -> str:
        return "tty1"

    object.__setattr__(state, "biffd_tty_name", accepts)
    first = await _biffd_registers(state, "sess-1")
    second = await _biffd_registers(state, "sess-2")

    await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})
    await kai.client.call_tool("who", {"_caller": caller_for("sess-2")})
    await rig.stack.aclose()  # the MCP server shuts down; biffd's rows must survive it

    keys = {f"{s.user}:{s.tty}" for s in await state.relay.get_sessions()}
    logouts = [e for e in await state.relay.get_wtmp() if e.event == "logout"]
    assert (state.bound_session_id, keys, logouts) == (
        "sess-2",
        {first, second},
        [],
    )
