"""Unstamped harness calls share the presence declared at MCP startup."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.server.caller_policy import CallerPolicy
from biff.testing import RecordingClient, Transcript
from tests._state import create_state


@pytest.mark.parametrize("enabled", [False, True])
async def test_unstamped_tools_use_startup_presence_only_when_opted_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, enabled: bool
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "devin-startup")
    marker = tmp_path / ".punt-labs/biff/enabled"
    marker.parent.mkdir(parents=True)
    marker.touch()
    state = create_state(
        BiffConfig(user="devin", repo_name="test-default-caller"),
        tmp_path / "data",
        repo_root=tmp_path,
        repo_common_root=tmp_path,
        follow_enablement=True,
    )
    caller = CallerPolicy.for_launch("devin" if enabled else None, "stdio")
    server = create_server(state, default_caller=caller)
    if enabled:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "changed-after-startup")
    async with Client(server) as client:
        recorder = RecordingClient(client, Transcript(title="Unstamped Devin"))
        startup = await state.relay.get_sessions()
        assert len(startup) == 1
        assert startup[0].user == "devin"
        assert state.bound_session_id == "devin-startup"
        startup_key = state.session_key
        if enabled:
            assert "devin" in await recorder.call("who", _caller=None)
            assert "No new messages." in await recorder.call(
                "read_messages", _caller=None
            )
            await recorder.call("write", to="devin", message="round trip", _caller=None)
            assert "round trip" in await recorder.call("read_messages", _caller=None)
            assert "round trip" not in await recorder.call(
                "read_messages", _caller=None
            )
            assert state.session_key == startup_key
            sessions = await state.relay.get_sessions()
            assert len(sessions) == 1
            assert sessions[0].user == "devin"
        else:
            for tool, args in (
                ("who", {}),
                ("write", {"to": "devin", "message": "refused"}),
                ("read_messages", {}),
            ):
                with pytest.raises(ToolError, match="stamping hook"):
                    await recorder.call(tool, _caller=None, **args)
