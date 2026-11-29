"""MCP protocol integration tests.

These tests exercise biff tools through the full MCP protocol path:
Client -> FastMCPTransport -> FastMCP server -> tool closure -> response.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

import anyio
import pytest
from fastmcp.client.transports import FastMCPTransport
from mcp.types import TextContent

from biff.models import BiffConfig, UserSession
from biff.relay import LocalRelay
from biff.server.app import create_server
from biff.server.state import ServerState
from biff.testing import NotificationTracker
from biff.testing.caller import StampedClient
from tests._state import create_state

from .conftest import CallToolResult

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import Client

    from tests._daemon_rig import DaemonCaller, DaemonRig

_ERIC_TTY = "tty2"


@pytest.mark.parametrize("cleanup_fails", [False, True])
async def test_mcp_tracks_checkout_markers_after_startup(
    config: BiffConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    *,
    cleanup_fails: bool,
) -> None:
    monkeypatch.setattr("biff._stdlib.biff_on_path", lambda: True)
    repo = tmp_path / "repo"
    local = repo / ".punt-labs/local/biff"
    local.mkdir(parents=True)
    state = create_state(
        config, tmp_path / "data", repo_root=repo, follow_enablement=True
    )
    server = create_server(state)

    async def wait_for_binding(*, bound: bool) -> None:
        with anyio.fail_after(5):
            while state.is_bound != bound:
                await anyio.sleep(0.05)

    async with StampedClient(FastMCPTransport(server)) as client:
        assert "disabled in this repo" in _text(await client.call_tool("who", {}))
        assert "Polling:" in _text(await client.call_tool("get_poll_status", {}))
        assert "Poll interval set" in _text(
            await client.call_tool("set_poll_interval", {"interval": "5s"})
        )
        assert "disabled in this repo" not in _text(
            await client.call_tool("biff_relay", {"relay_type": "local", "local": True})
        )
        assert not state.is_bound
        (local / "enabled").touch()
        await wait_for_binding(bound=True)
        assert "disabled in this repo" not in _text(await client.call_tool("who", {}))
        disabled = local / "disabled"

        async def failing_logout(_state: ServerState) -> None:
            msg = "test logout failure"
            raise OSError(msg)

        with monkeypatch.context() as patch:
            if cleanup_fails:
                patch.setattr("biff.server.app._append_logout_event", failing_logout)
            disabled.touch()
            await wait_for_binding(bound=False)
        if cleanup_fails:
            assert "Could not reconcile checkout activation" in caplog.text
        assert ".punt-labs/local/biff/disabled" in _text(
            await client.call_tool("status", {})
        )
        assert "disabled in this repo" in _text(await client.call_tool("who", {}))
        disabled.unlink()
        await wait_for_binding(bound=True)


@pytest.fixture
def tracker() -> NotificationTracker:
    """Counts the tool-list notifications a tracked client receives."""
    return NotificationTracker()


@pytest.fixture
async def tracked_kai(
    rig: DaemonRig, config: BiffConfig, tracker: NotificationTracker
) -> AsyncIterator[DaemonCaller]:
    """Kai's client of the initialize handshake, with its notifications tracked."""
    from tests._session_reset import reset_session

    reset_session()
    # These tests exercise the initialize handshake and its unsolicited back-channel;
    # behind ``biff mcp`` biffd holds presence, so the description is biffd's.
    yield await rig.client(
        config.user, config=config, tracker=tracker, served_by_biffd=True
    )
    reset_session()


@pytest.fixture
def tracked_client(
    tracked_kai: DaemonCaller, tracker: NotificationTracker
) -> tuple[Client[Any], NotificationTracker]:
    """MCP client with notification tracking."""
    return tracked_kai.client, tracker


class _TrackedKai:
    """Tests of the handshake: kai, and ``state``, are the tracked client's."""

    @pytest.fixture
    def kai(self, tracked_kai: DaemonCaller) -> DaemonCaller:
        return tracked_kai


def _text(result: CallToolResult) -> str:
    """Extract text from the first content block of a tool result."""
    block = result.content[0]
    assert isinstance(block, TextContent)
    return block.text


class TestSessionCapture(_TrackedKai):
    """Verify CaptureSession: session captured during initialize."""

    async def test_session_captured_on_initialize(
        self,
        tracked_client: tuple[Client[Any], NotificationTracker],
    ) -> None:
        """Session reference is captured during initialize, not first tool call.

        SessionCaptureMiddleware captures it during on_initialize, corresponding
        to CaptureSession in notification.tex §6, so push works without a request.
        """
        from biff.server.process_session import PROCESS_SESSION

        # No tool call has been made — only initialize has fired.
        # The middleware should have captured the session.
        assert PROCESS_SESSION.handshake_delivery._session is not None

    async def test_suspenders_path_before_first_tool_call(
        self,
        tracked_client: tuple[Client[Any], NotificationTracker],
    ) -> None:
        """Suspenders notification works before any tool call.

        Call notify_tool_list_changed() outside tool context to exercise the
        stored session captured during on_initialize.
        """
        import asyncio

        from biff.server.process_session import PROCESS_SESSION

        _, tracker = tracked_client
        before = tracker.tool_list_changed_count
        # Simulate what the poller does: send notification outside tool context
        await PROCESS_SESSION.handshake_delivery.notify()
        await asyncio.sleep(0.05)
        assert tracker.tool_list_changed_count > before


class TestToolListing:
    async def test_lists_all_tools(self, biff_client: Client[Any]) -> None:
        tools = await biff_client.list_tools()
        names = {t.name for t in tools}
        expected = {
            "biff",
            "biff_relay",
            "mesg",
            "read_messages",
            "finger",
            "write",
            "wall",
            "who",
            "plan",
            "talk",
            "talk_read",
            "talk_listen",
            "talk_end",
            "tty",
            "last",
            "set_poll_interval",
            "get_poll_status",
            "status",
        }
        assert names == expected

    async def test_tools_have_descriptions(self, biff_client: Client[Any]) -> None:
        tools = await biff_client.list_tools()
        for tool in tools:
            assert tool.description, f"{tool.name} has no description"

    async def test_tools_have_input_schemas(self, biff_client: Client[Any]) -> None:
        tools = await biff_client.list_tools()
        for tool in tools:
            assert tool.input_schema is not None, f"{tool.name} has no schema"


class TestAlwaysLoadMeta:
    """Verify the poll-marker tools opt out of Claude Code tool deferral.

    Claude Code defers all MCP tools by default (loaded only via
    ToolSearch), and a deferred tool's runtime-mutated description is not
    reliably visible to the model.  biff surfaces incoming activity by
    mutating the ``talk`` and ``read_messages`` descriptions, so both must
    carry ``_meta['anthropic/alwaysLoad'] == True`` on the wire — the flag
    Claude Code honors to keep a tool always-loaded.  Every other tool
    stays deferred for token efficiency.
    """

    _ALWAYS_LOAD = "anthropic/alwaysLoad"

    async def _meta_for(self, client: Client[Any], name: str) -> dict[str, Any]:
        tools = await client.list_tools()
        for tool in tools:
            if tool.name == name:
                assert tool.meta is not None, f"{name} has no _meta"
                return tool.meta
        raise AssertionError(f"{name} tool not found")

    async def test_talk_is_always_loaded(self, biff_client: Client[Any]) -> None:
        meta = await self._meta_for(biff_client, "talk")
        assert meta.get(self._ALWAYS_LOAD) is True

    async def test_read_messages_is_always_loaded(
        self, biff_client: Client[Any]
    ) -> None:
        meta = await self._meta_for(biff_client, "read_messages")
        assert meta.get(self._ALWAYS_LOAD) is True

    async def test_non_marker_tool_is_deferred(self, biff_client: Client[Any]) -> None:
        meta = await self._meta_for(biff_client, "who")
        assert self._ALWAYS_LOAD not in meta


class TestPlanToolProtocol:
    async def test_set_plan(self, biff_client: Client[Any], state: ServerState) -> None:
        result = await biff_client.call_tool("plan", {"message": "refactoring auth"})
        assert "refactoring auth" in _text(result)
        session = await state.relay.get_session(state.session_key)
        assert session is not None
        assert session.plan == "refactoring auth"

    async def test_update_plan(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        await biff_client.call_tool("plan", {"message": "first plan"})
        await biff_client.call_tool("plan", {"message": "second plan"})
        session = await state.relay.get_session(state.session_key)
        assert session is not None
        assert session.plan == "second plan"


class TestBiffToggleProtocol:
    async def test_disable(self, biff_client: Client[Any], state: ServerState) -> None:
        result = await biff_client.call_tool("mesg", {"enabled": False})
        assert "is n" in _text(result)
        session = await state.relay.get_session(state.session_key)
        assert session is not None
        assert session.biff_enabled is False

    async def test_enable(self, biff_client: Client[Any], state: ServerState) -> None:
        await biff_client.call_tool("mesg", {"enabled": False})
        result = await biff_client.call_tool("mesg", {"enabled": True})
        assert "is y" in _text(result)
        session = await state.relay.get_session(state.session_key)
        assert session is not None
        assert session.biff_enabled is True


class TestFingerProtocol:
    async def test_unknown_user(self, biff_client: Client[Any]) -> None:
        result = await biff_client.call_tool("finger", {"user": "nobody"})
        assert "Never logged in" in _text(result)

    async def test_shows_plan(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        await state.relay.update_session(
            UserSession(user="eric", tty=_ERIC_TTY, plan="reviewing PRs")
        )
        result = await biff_client.call_tool("finger", {"user": "eric"})
        text = _text(result)
        assert "reviewing PRs" in text
        assert "Login: eric" in text

    async def test_at_prefix(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        await state.relay.update_session(
            UserSession(user="eric", tty=_ERIC_TTY, plan="coding")
        )
        result = await biff_client.call_tool("finger", {"user": "@eric"})
        assert "coding" in _text(result)


class TestWhoProtocol:
    async def test_always_includes_self(self, biff_client: Client[Any]) -> None:
        result = await biff_client.call_tool("who", {})
        assert "kai" in _text(result)

    async def test_lists_active(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        await state.relay.update_session(
            UserSession(user="kai", tty="tty1", plan="coding")
        )
        await state.relay.update_session(
            UserSession(user="eric", tty=_ERIC_TTY, plan="reviewing")
        )
        result = await biff_client.call_tool("who", {})
        text = _text(result)
        assert "kai" in text
        assert "eric" in text


class TestSendMessageProtocol:
    async def test_send(self, biff_client: Client[Any], state: ServerState) -> None:
        await state.relay.update_session(UserSession(user="eric", tty=_ERIC_TTY))
        result = await biff_client.call_tool(
            "write",
            {"to": f"eric:{_ERIC_TTY}", "message": "PR is ready"},
        )
        assert "eric" in _text(result)
        unread = await state.relay.fetch(f"eric:{_ERIC_TTY}")
        assert len(unread) == 1
        assert unread[0].body == "PR is ready"

    async def test_send_with_at_prefix(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        await state.relay.update_session(UserSession(user="eric", tty=_ERIC_TTY))
        await biff_client.call_tool(
            "write",
            {"to": f"@eric:{_ERIC_TTY}", "message": "hello"},
        )
        unread = await state.relay.fetch(f"eric:{_ERIC_TTY}")
        assert len(unread) == 1
        assert unread[0].to_user == f"eric:{_ERIC_TTY}"


class TestCheckMessagesProtocol:
    async def test_no_messages(self, biff_client: Client[Any]) -> None:
        result = await biff_client.call_tool("read_messages", {})
        assert "No new messages" in _text(result)

    async def test_receives_and_marks_read(
        self, biff_client: Client[Any], state: ServerState
    ) -> None:
        from biff.models import Message

        await state.relay.deliver(
            Message(
                from_user="eric",
                to_user=state.session_key,
                body="check this out",
            )
        )
        result = await biff_client.call_tool("read_messages", {})
        text = _text(result)
        assert "eric" in text
        assert "check this out" in text

        # Second call shows no new messages
        result = await biff_client.call_tool("read_messages", {})
        assert "No new messages" in _text(result)


class TestDynamicDescriptionProtocol(_TrackedKai):
    """Verify check_messages description updates through MCP protocol."""

    async def _get_check_description(self, client: Client[Any]) -> str:
        tools = await client.list_tools()
        for tool in tools:
            if tool.name == "read_messages":
                assert tool.description is not None
                return tool.description
        raise AssertionError("read_messages tool not found")

    async def test_default_description(self, biff_client: Client[Any]) -> None:
        desc = await self._get_check_description(biff_client)
        assert "Check your inbox" in desc

    async def test_shows_unread_after_tool_call(
        self, biff_client: Client[Any], state: ServerState, shared_data_dir: Path
    ) -> None:
        from biff.models import Message

        await biff_client.call_tool("who", {})  # biffd keeps mail of a session it knows
        await LocalRelay(shared_data_dir).deliver(
            Message(
                from_user="eric",
                to_user=state.config.user,  # kai's shared inbox
                body="auth module ready",
            )
        )
        # Call any tool to trigger refresh
        await biff_client.call_tool("plan", {"message": "working"})
        desc = await self._get_check_description(biff_client)
        assert "1 unread" in desc

    async def test_reverts_after_check(
        self, biff_client: Client[Any], state: ServerState, shared_data_dir: Path
    ) -> None:
        from biff.models import Message

        await biff_client.call_tool("who", {})  # biffd keeps mail of a session it knows
        await LocalRelay(shared_data_dir).deliver(
            Message(
                from_user="eric",
                to_user=state.config.user,  # kai's shared inbox
                body="hello",
            )
        )
        await biff_client.call_tool("plan", {"message": "working"})
        desc = await self._get_check_description(biff_client)
        assert "1 unread" in desc
        # Check messages clears unread: biffd counts the read at the next request
        await biff_client.call_tool("read_messages", {})
        await biff_client.call_tool("who", {})
        desc = await self._get_check_description(biff_client)
        assert "Check your inbox" in desc
        assert "unread" not in desc

    async def test_fires_tool_list_changed_notification(
        self,
        tracked_client: tuple[Client[Any], NotificationTracker],
        state: ServerState,
        shared_data_dir: Path,
    ) -> None:
        """Tool call that changes the description sends list_changed."""
        from biff.models import Message

        client, tracker = tracked_client
        assert tracker.tool_list_changed_count == 0
        before = tracker.tool_list_changed_count
        await LocalRelay(shared_data_dir).deliver(
            Message(
                from_user="eric",
                to_user=state.config.user,  # kai's shared inbox
                body="PR ready",
            )
        )
        # Calling any tool triggers refresh, which should fire notification
        await client.call_tool("who", {})
        assert tracker.tool_list_changed_count > before

    async def test_no_notification_when_description_unchanged(
        self,
        tracked_client: tuple[Client[Any], NotificationTracker],
    ) -> None:
        """Tool call with no description change skips notification."""
        client, tracker = tracked_client
        # First call may fire a notification (initial refresh);
        # capture baseline.
        await client.call_tool("who", {})
        before = tracker.tool_list_changed_count
        # Second call — no messages, description stays the same
        await client.call_tool("who", {})
        assert tracker.tool_list_changed_count == before


class TestPendingNotifyRecoveryProtocol:
    """Integration-tier coverage for the ``_pending_notify`` recovery path.

    ``tests/test_server/test_notify_reliability_repro.py`` proves the
    recovery contract at the unit tier against a ``MagicMock(spec=
    ServerSession)``. This test drives the same drop-then-flush cycle
    through a real ``FastMCPTransport`` client/session pair and asserts
    the flush arrives as a genuine ``tools/list_changed`` notification
    observed by a second, reconnected client — an end-to-end assertion
    the unit tier cannot make, since it never has a live transport to
    observe delivery on.

    A faithful transport-level failure (severing the wire itself) isn't
    reachable through ``FastMCPTransport`` — it's an in-memory transport
    with no socket to sever. The closest honest failure injection is
    patching the *real*, transport-bound ``ServerSession``'s
    ``send_tool_list_changed`` for exactly one call, which reproduces
    the same "session alive, send raises" failure mode the suspenders
    path's ``except Exception`` branch is written to handle, without
    faking or mocking the session object itself.
    """

    async def test_dropped_notification_flushes_on_reconnect(
        self, rig: DaemonRig, config: BiffConfig, shared_data_dir: Path
    ) -> None:
        import asyncio
        from unittest.mock import AsyncMock, patch

        from biff.models import Message
        from biff.server.arrivals_snapshot import ArrivalsSnapshot
        from biff.server.process_session import PROCESS_SESSION
        from biff.testing import NotificationTracker
        from tests._session_reset import reset_session

        reset_session()
        link = rig.link(config.user)
        first = await rig.client(
            config.user,
            link,
            config=config,
            tracker=NotificationTracker(),
            served_by_biffd=True,
        )
        state = first.state
        transport = first.client.transport
        assert isinstance(transport, FastMCPTransport)
        mcp = transport.server
        try:
            await first.call("who")  # biffd keeps mail of a session it knows
            assert PROCESS_SESSION.handshake_delivery._session is not None
            live_session = PROCESS_SESSION.handshake_delivery._session

            await LocalRelay(shared_data_dir).deliver(
                Message(from_user="eric", to_user=state.config.user, body="hi")
            )
            arrivals = (await link.look(first.session_id, "arrivals")).data
            assert isinstance(arrivals, dict)
            # Simulate a feed event with no request Context active (the
            # suspenders path) against the session this client actually
            # captured at initialize, patched to fail for exactly this one send.
            with patch.object(
                live_session,
                "send_tool_list_changed",
                AsyncMock(side_effect=anyio.ClosedResourceError("transport wedged")),
            ):
                await state.snapshots.show(
                    ArrivalsSnapshot.of(cast("dict[str, object]", arrivals)),
                    state.snapshots.ticket(),
                )
            assert PROCESS_SESSION.handshake_delivery._pending_notify

            tracker = NotificationTracker()
            async with StampedClient(
                FastMCPTransport(mcp), message_handler=tracker, mode="legacy"
            ):
                # A genuine reconnect: on_initialize -> capture_session()
                # sees _pending_notify still set and flushes it on the
                # freshly captured session — observed here as a real
                # tools/list_changed notification over the wire, not a
                # module-global assertion.
                await asyncio.sleep(0.05)
                assert tracker.tool_list_changed_count >= 1, (
                    "reconnect must flush the notification the first "
                    "client's session never received"
                )
                assert not PROCESS_SESSION.handshake_delivery._pending_notify
        finally:
            reset_session()
