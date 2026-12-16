"""A biffd that refuses or is absent must not prevent MCP discovery."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError

from biff.client.caller_identity import CallerIdentity
from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError, DaemonUnreachableError
from biff.client.identity import ClientIdentity
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.server_factory import ServerFactory
from biff.testing.caller import DEFAULT_CALLER, StampedClient
from biff.wire.frame_reply import ErrorCode
from biff.wire.models import BiffConfig
from tests._state import create_state

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


async def _refuses(identity: ClientIdentity) -> DaemonClient:
    del identity
    raise DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's")


async def _down(identity: ClientIdentity) -> DaemonClient:
    del identity
    msg = "biffd is not running"
    raise DaemonUnreachableError(msg)


_LINKS: dict[str, tuple[Callable[[ClientIdentity], Awaitable[DaemonClient]], str]] = {
    "refused": (_refuses, "relay settings must equal"),
    "down": (_down, "biffd is not running"),
}


@pytest.mark.parametrize("how", sorted(_LINKS))
@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("explicit_user", [False, True])
@pytest.mark.usefixtures("tmp_path")
async def test_biffd_failure_allows_discovery_and_reports_tool_error(
    monkeypatch: pytest.MonkeyPatch,
    how: str,
    *,
    declared: bool,
    explicit_user: bool,
) -> None:
    if declared:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "test-session")
    connect, cause = _LINKS[how]
    state = create_state(BiffConfig(user="kai", repo_name="test"))
    default_caller = CallerIdentity("fixed-startup", "kai") if explicit_user else None
    server = ServerFactory.create_server(state, default_caller=default_caller)
    McpAssembly.answer_from(
        McpLink(user="kai", cwd="/w", connect=connect, settle_seconds=0.1),
        server,
        state,
    )
    async with asyncio.timeout(5):
        async with StampedClient.declaring(
            None if explicit_user else DEFAULT_CALLER,
            FastMCPTransport(server),
            mode="legacy",
        ) as client:
            assert client.initialize_result is not None
            assert await client.list_tools()
            with pytest.raises(ToolError, match=cause):
                await client.call_tool("who", {})
            if explicit_user:
                assert state.bound_session_id == "fixed-startup"
