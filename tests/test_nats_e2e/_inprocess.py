"""The in-process tracked clients the poller-behaviour tests still build.

These two fixtures serve the cases about the in-process poller (inbox push, talk
push, push versus poll, KV watcher survival), which test behaviour the in-process
server owns and the daemon does not.  They go with that server.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.testing import NotificationTracker
from biff.testing.caller import StampedClient
from tests._session_reset import reset_session
from tests._state import create_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from fastmcp import Client

    from biff.server.state import ServerState

__all__ = ["eric_tracked", "kai_tracked"]

_TEST_REPO = "_test-nats-e2e"


@pytest.fixture
async def kai_tracked(
    nats_server: str, tmp_path: Path
) -> AsyncIterator[tuple[Client[Any], NotificationTracker, ServerState]]:
    """MCP client for kai with notification tracking and NatsRelay."""
    reset_session()
    tracker = NotificationTracker()
    config = BiffConfig(user="kai", repo_name=_TEST_REPO, relay_url=nats_server)
    state = create_state(config, tmp_path / "kai", hostname="test-host", pwd="/test")
    mcp = create_server(state)
    async with StampedClient(
        FastMCPTransport(mcp),
        message_handler=tracker,
        mode="legacy",
    ) as client:
        await client.call_tool("who", {})
        yield client, tracker, state
    reset_session()


@pytest.fixture
async def eric_tracked(
    nats_server: str, tmp_path: Path
) -> AsyncIterator[tuple[Client[Any], NotificationTracker, ServerState]]:
    """MCP client for eric with notification tracking and NatsRelay."""
    tracker = NotificationTracker()
    config = BiffConfig(user="eric", repo_name=_TEST_REPO, relay_url=nats_server)
    state = create_state(
        config,
        tmp_path / "eric",
        hostname="test-host",
        pwd="/test",
    )
    mcp = create_server(state)
    async with StampedClient(
        FastMCPTransport(mcp),
        message_handler=tracker,
        mode="legacy",
    ) as client:
        await client.call_tool("who", {})
        yield client, tracker, state
