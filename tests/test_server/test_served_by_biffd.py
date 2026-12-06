"""A server whose session biffd holds registers, heartbeats and releases nothing."""

from __future__ import annotations

import asyncio

import pytest

from biff.server.state import ServerState
from biff.session_registry import register_session
from biff.session_routing import SessionRouting
from biff.testing.caller import caller_for
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

__all__ = ["rig"]


@pytest.fixture
async def kai(rig: DaemonRig) -> DaemonCaller:
    return await rig.unbound_client("kai", "_test-biffd", hostname="h", pwd="/p")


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


async def test_a_repoint_waits_for_a_running_call_of_the_old_session(
    kai: DaemonCaller,
) -> None:
    """A call for another session must not re-point under a running tool."""
    state = kai.state

    async def accepts() -> str:
        return "tty1"

    object.__setattr__(state, "biffd_tty_name", accepts)
    started, release = asyncio.Event(), asyncio.Event()
    seen: list[str | None] = []

    @kai.server.tool
    async def slow() -> str:
        started.set()
        await release.wait()
        seen.append(state.bound_session_id)
        return "done"

    await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})
    first = asyncio.create_task(
        kai.client.call_tool("slow", {"_caller": caller_for("sess-1")})
    )
    await started.wait()
    second = asyncio.create_task(
        kai.client.call_tool("who", {"_caller": caller_for("sess-2")})
    )
    await asyncio.sleep(0.3)
    assert state.bound_session_id == "sess-1", "re-pointed under a running tool"

    release.set()
    await first
    await second

    assert (seen, state.bound_session_id) == (["sess-1"], "sess-2")


async def _until_biffd_holds(rig: DaemonRig, session_id: str) -> None:
    deadline = asyncio.get_running_loop().time() + 5.0
    while session_id not in {s.session_id for s in rig.daemon.status().sessions}:
        assert asyncio.get_running_loop().time() < deadline, "biffd never held it"
        await asyncio.sleep(0.02)


async def test_a_declared_session_reaches_biffd_with_no_tool_call(
    rig: DaemonRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "env-sess")

    kai = await rig.unbound_client("kai", "_test-biffd")

    assert kai.state.bound_session_id == "env-sess"
    await _until_biffd_holds(rig, "env-sess")


async def test_a_call_for_the_declared_session_does_not_attach_again(
    rig: DaemonRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "env-sess")
    kai = await rig.unbound_client("kai", "_test-biffd")
    await _until_biffd_holds(rig, "env-sess")
    bound = kai.state.session_bound
    binds: list[str] = []

    def counted(routing: SessionRouting) -> None:
        binds.append(routing.session_id)
        bound(routing)

    object.__setattr__(kai.state, "session_bound", counted)

    await kai.client.call_tool("who", {"_caller": caller_for("env-sess")})

    assert (kai.state.bound_session_id, binds) == ("env-sess", [])


async def test_a_call_for_another_session_repoints_from_the_declared_one(
    rig: DaemonRig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "env-sess")
    kai = await rig.unbound_client("kai", "_test-biffd")
    await _until_biffd_holds(rig, "env-sess")

    await kai.client.call_tool("who", {"_caller": caller_for("cleared")})

    assert kai.state.bound_session_id == "cleared"
    await _until_biffd_holds(rig, "cleared")
