"""A server started under a declared session is present before any tool call."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.server.state import ServerState
from biff.testing.caller import StampedClient
from tests._state import create_state


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-startup", poll_interval=0.05),
        tmp_path / "data",
        hostname="h",
        pwd="/p",
        unread_dir=tmp_path / "unread",
    )


@pytest.mark.parametrize("value", [None, "", "../evil", "a" * 129])
async def test_absent_or_malformed_env_session_stays_unbound(
    state: ServerState, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", value)
    async with StampedClient(FastMCPTransport(create_server(state))):
        assert state.bound_session_id is None
        assert await state.relay.get_sessions() == []
