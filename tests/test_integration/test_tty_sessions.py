"""TTY session integration tests.

Proves core properties of multi-session support through the MCP
protocol path:

1. Two sessions of the same user coexist in /who
2. /write @user delivers to user mailbox (POP, first reader consumes)
3. /write @user:tty delivers to one session (unicast)
4. /read merges user and TTY inboxes
5. Broadcasts persist when user has no sessions
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from mcp.types import TextContent

if TYPE_CHECKING:
    from fastmcp import Client

    from tests._daemon_rig import DaemonCaller, DaemonRig

_TEST_REPO = "_test-integration"


def _text(result: Any) -> str:
    """Extract text from the first content block of a tool result."""
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


@pytest.fixture
async def kai_session_1(rig: DaemonRig) -> DaemonCaller:
    return await rig.client(
        "kai", session_id="kai-1", hostname="host-a", pwd="/project/a"
    )


@pytest.fixture
async def kai_session_2(rig: DaemonRig) -> DaemonCaller:
    return await rig.client(
        "kai", session_id="kai-2", hostname="host-a", pwd="/project/b"
    )


@pytest.fixture
async def eric_session(rig: DaemonRig) -> DaemonCaller:
    return await rig.client(
        "eric", session_id="eric-1", hostname="host-b", pwd="/project/c"
    )


@pytest.fixture
def kai_tty1(kai_session_1: DaemonCaller) -> Client[Any]:
    return kai_session_1.client


@pytest.fixture
def kai_tty2(kai_session_2: DaemonCaller) -> Client[Any]:
    return kai_session_2.client


@pytest.fixture
def eric_client(eric_session: DaemonCaller) -> Client[Any]:
    return eric_session.client


class TestTTYSessionCoexistence:
    """Two sessions of the same user coexist in /who."""

    async def test_who_shows_both_ttys(
        self,
        kai_tty1: Client[Any],
        kai_tty2: Client[Any],
    ) -> None:
        # Register both sessions via tool calls
        await kai_tty1.call_tool("plan", {"message": "session 1"})
        await kai_tty2.call_tool("plan", {"message": "session 2"})
        # Who from either session should show both
        result = await kai_tty1.call_tool("who", {})
        text = _text(result)
        assert "tty1" in text
        assert "tty2" in text


class TestMulticastDelivery:
    """/write @user delivers to user mailbox — first reader consumes (POP)."""

    async def test_first_reader_consumes_broadcast(
        self,
        kai_tty1: Client[Any],
        kai_tty2: Client[Any],
        eric_client: Client[Any],
    ) -> None:
        # Register kai sessions
        await kai_tty1.call_tool("plan", {"message": "working"})
        await kai_tty2.call_tool("plan", {"message": "also working"})
        # Eric sends to @kai (broadcast → user mailbox)
        await eric_client.call_tool("write", {"to": "kai", "message": "PR ready"})
        # First reader gets the message
        r1 = await kai_tty1.call_tool("read_messages", {})
        assert "PR ready" in _text(r1)
        # biffd counts the read at the session's next request
        await kai_tty1.call_tool("who", {})
        # Second reader sees nothing — POP semantics
        r2 = await kai_tty2.call_tool("read_messages", {})
        assert "No new messages" in _text(r2)


class TestUnicastDelivery:
    """/write @user:tty delivers to one session only."""

    async def test_targeted_reaches_one_session(
        self,
        kai_tty1: Client[Any],
        kai_tty2: Client[Any],
        eric_client: Client[Any],
    ) -> None:
        # Register kai sessions
        await kai_tty1.call_tool("plan", {"message": "working"})
        await kai_tty2.call_tool("plan", {"message": "also working"})
        # Eric sends to @kai:tty1 specifically
        await eric_client.call_tool(
            "write",
            {"to": "kai:tty1", "message": "for tty1 only"},
        )
        # Only tty1 should receive the message
        r1 = await kai_tty1.call_tool("read_messages", {})
        r2 = await kai_tty2.call_tool("read_messages", {})
        assert "for tty1 only" in _text(r1)
        assert "No new messages" in _text(r2)


class TestPerTTYIsolation:
    """Targeted messages are per-TTY — reading one doesn't affect another."""

    async def test_read_isolation(
        self,
        kai_tty1: Client[Any],
        kai_tty2: Client[Any],
        eric_client: Client[Any],
    ) -> None:
        # Register kai sessions
        await kai_tty1.call_tool("plan", {"message": "working"})
        await kai_tty2.call_tool("plan", {"message": "also working"})
        # Eric sends targeted messages to each session
        await eric_client.call_tool("write", {"to": "kai:tty1", "message": "for tty1"})
        await eric_client.call_tool("write", {"to": "kai:tty2", "message": "for tty2"})
        # Each session sees only its own message
        r1 = await kai_tty1.call_tool("read_messages", {})
        r2 = await kai_tty2.call_tool("read_messages", {})
        assert "for tty1" in _text(r1)
        assert "for tty2" not in _text(r1)
        assert "for tty2" in _text(r2)
        assert "for tty1" not in _text(r2)


class TestOfflineDelivery:
    """Broadcast persists when user has no active sessions."""

    async def test_broadcast_persists_offline(self, rig: DaemonRig) -> None:
        # Eric sends to @kai — kai has NO active session (offline delivery)
        eric = await rig.client(
            "eric", session_id="eric-1", hostname="host-b", pwd="/project/c"
        )
        await eric.call("write", to="@kai", message="offline msg")

        # Kai comes online later and reads the message
        kai = await rig.client(
            "kai", session_id="kai-1", hostname="host-a", pwd="/project/a"
        )
        assert "offline msg" in await kai.call("read_messages")


class TestDualInboxMerge:
    """/read shows both broadcast and targeted messages."""

    async def test_read_merges_both_inboxes(
        self,
        kai_tty1: Client[Any],
        eric_client: Client[Any],
    ) -> None:
        await kai_tty1.call_tool("plan", {"message": "working"})
        # Eric sends a broadcast and a targeted message
        await eric_client.call_tool("write", {"to": "kai", "message": "broadcast msg"})
        await eric_client.call_tool(
            "write", {"to": "kai:tty1", "message": "targeted msg"}
        )
        # Kai's /read shows both
        r = await kai_tty1.call_tool("read_messages", {})
        text = _text(r)
        assert "broadcast msg" in text
        assert "targeted msg" in text
