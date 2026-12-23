"""Unstamped harness calls share the presence declared at MCP startup."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

import pytest
from fastmcp.exceptions import ToolError

from biff.mcp.caller_policy import CallerPolicy
from biff.testing import RecordingClient, Transcript
from biff.wire._stdlib import is_enabled
from biff.wire.models import BiffConfig
from tests._state import session_key_of

if TYPE_CHECKING:
    from pathlib import Path

    from tests._daemon_rig import DaemonRig


@pytest.fixture
def config() -> BiffConfig:
    return BiffConfig(user="bot", repo_name="test-default-caller")


@pytest.mark.parametrize("enabled", [False, True])
async def test_unstamped_tools_use_startup_presence_only_when_opted_in(
    rig: DaemonRig,
    config: BiffConfig,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    enabled: bool,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "bot-startup")
    marker = tmp_path / ".punt-labs/biff/enabled"
    marker.parent.mkdir(parents=True)
    marker.touch()
    caller = CallerPolicy.for_launch(config.user if enabled else None)
    if enabled:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "changed-after-startup")
    agent = await rig.client(
        config.user,
        config=config,
        default_caller=caller,
        stamped=False,
        bound=False,
        repo_root=tmp_path,
        repo_common_root=tmp_path,
        markers=partial(is_enabled, tmp_path),
    )
    state = agent.state
    recorder = RecordingClient(agent.client, Transcript(title="Unstamped agent"))
    startup = await agent.relay.get_sessions()
    assert len(startup) == 1
    assert startup[0].user == config.user
    assert state.bound_session_id == "bot-startup"
    startup_key = session_key_of(state)
    if enabled:
        assert config.user in await recorder.call("who", _caller=None)
        assert "No new messages." in await recorder.call("read_messages", _caller=None)
        await recorder.call("write", to=config.user, message="round trip", _caller=None)
        assert "round trip" in await recorder.call("read_messages", _caller=None)
        assert "round trip" not in await recorder.call("read_messages", _caller=None)
        assert session_key_of(state) == startup_key
        sessions = await agent.relay.get_sessions()
        assert len(sessions) == 1
        assert sessions[0].user == config.user
    else:
        for tool, args in (
            ("who", {}),
            ("write", {"to": config.user, "message": "refused"}),
            ("read_messages", {}),
        ):
            with pytest.raises(ToolError, match="stamping hook"):
                await recorder.call(tool, _caller=None, **args)
