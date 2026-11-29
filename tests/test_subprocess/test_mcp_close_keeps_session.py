"""Closing a daemon-transport MCP server leaves the session biffd holds."""

from __future__ import annotations

import asyncio
import sys
from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import StdioTransport

from biff.config import get_repo_slug, sanitize_repo_name
from biff.nats_relay import NatsRelay
from biff.testing.caller import StampedClient, caller_for

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

pytestmark = [
    pytest.mark.subprocess,
    pytest.mark.nats_local,
    pytest.mark.usefixtures("biffd"),
]

_TICKS = 12


@pytest.fixture
def biffd_environment(nats_server: str) -> dict[str, str]:
    return {"BIFF_RELAY_URL": nats_server}


@pytest.fixture
async def watcher(nats_server: str, repo: Path) -> AsyncIterator[NatsRelay]:
    """A client of the relay biffd and the MCP server share, outside both."""
    relay = NatsRelay(
        url=nats_server, repo_name=sanitize_repo_name(get_repo_slug(repo) or repo.name)
    )
    yield relay
    await relay.close()


async def _listed(watcher: NatsRelay, user: str) -> bool:
    return any(s.user == user for s in await watcher.get_sessions())


async def test_the_presence_row_survives_its_mcp_server_closing(
    shared_data_dir: Path, repo: Path, nats_server: str, watcher: NatsRelay
) -> None:
    # biffd keeps a session after its connection closes, for its retention; the
    # MCP server of that session must not delete the presence row on its way out.
    # No transport is named: the launch is the plugin's, so biffd is the default.
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "biff", "mcp", "--user", "kai"],
        env={
            "HOME": str(shared_data_dir),
            "PUNT_TELEMETRY": "off",
            "BIFF_RELAY_URL": nats_server,
        },
        cwd=str(repo),
    )
    async with StampedClient(transport, caller=caller_for("kai-session")) as kai:
        await kai.call_tool("plan", {"message": "still here"})
        before = await _listed(watcher, "kai")

    after: list[bool] = []
    for _ in range(_TICKS):  # teardown, and a sibling's sentinel reaper, run on ticks
        await asyncio.sleep(0.25)
        after.append(await _listed(watcher, "kai"))

    assert (before, after) == (True, [True] * _TICKS)
