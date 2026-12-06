"""The first identified call binds the server and registers that session."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from fastmcp.client.transports import FastMCPTransport
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.server.poller_supervisor import SentinelReaper
from biff.server.state import ServerState
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-attach"),
        tmp_path / "data",
        hostname="h",
        pwd="/p",
        unread_dir=tmp_path / "unread",
    )


async def test_nothing_is_registered_before_the_first_call(
    state: ServerState, tmp_path: Path
) -> None:
    async with StampedClient(FastMCPTransport(create_server(state))):
        assert not state.is_bound
        assert await state.relay.get_sessions() == []
        assert not (tmp_path / "unread").exists()


@pytest.mark.parametrize("mode", ["2026-07-28", "legacy"])
async def test_a_failed_attach_is_logged_without_session_content(
    state: ServerState,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    mode: Literal["2026-07-28", "legacy"],
) -> None:
    async def boom(*_a: object, **_k: object) -> None:
        raise RuntimeError("relay down")

    monkeypatch.setattr(SentinelReaper, "reap", boom)
    async with StampedClient(
        FastMCPTransport(create_server(state)), caller=caller_for("sess-x"), mode=mode
    ) as client:
        with (
            caplog.at_level("ERROR", logger="biff.server.app"),
            pytest.raises(MCPError) as exc,
        ):
            await client.call_tool("who", {})
    assert exc.value.code == INTERNAL_ERROR
    assert exc.value.message == "Internal server error"
    assert exc.value.data is None
    assert any(
        r.getMessage().startswith(
            "MCP session registration failed: RuntimeError at registration line "
        )
        and r.levelname == "ERROR"
        for r in caplog.records
    )
    assert "sess-x" not in caplog.text
    assert "relay down" not in caplog.text
