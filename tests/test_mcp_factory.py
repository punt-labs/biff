"""The MCP server factory leaves the session for the first call to declare."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import patch

import pytest
import typer
from fastmcp.exceptions import ToolError
from typer.testing import CliRunner

from biff.__main__ import app
from biff._cli_runtime import CliInvocation
from biff.cli_display import status_display
from biff.client.caller_identity import CallerIdentity
from biff.client.unread_dir import UNREAD_DIR
from biff.server.caller_policy import CallerPolicy
from biff.server.entrypoints import McpServerOptions
from biff.wire.models import BiffConfig
from biff.yaml_config_files import YamlConfigFiles
from tests._daemon_rig import REPO, DaemonRig, config, rig

__all__ = ["config", "rig"]


@pytest.mark.usefixtures("tmp_path")
def test_factory_creates_an_unbound_state_with_the_unread_directory() -> None:
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user="rmh").create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()
        )
    state = server.call_args.args[0]
    assert state.bound_session_id is None
    assert state.unread_dir == UNREAD_DIR
    assert state.unread_path is None


@pytest.mark.usefixtures("tmp_path")
def test_factory_hands_the_cli_toggle_to_the_server_state() -> None:
    toggle = CliInvocation.repo_toggle()
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user="rmh").create_server(
            toggle, YamlConfigFiles(), status_display()
        )
    assert server.call_args.args[0].toggle is toggle


@pytest.mark.usefixtures("tmp_path")
def test_factory_hands_the_cli_display_to_the_server_state() -> None:
    display = status_display()
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user="rmh").create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), display
        )
    assert server.call_args.args[0].display is display


def test_removed_pin_flags_are_rejected() -> None:
    for flag in ("--ethos-session", "--ethos-agent-id"):
        result = CliRunner().invoke(app, ["mcp", flag, "ses_1"])
        assert result.exit_code != 0
        assert "No such option" in result.output


@pytest.mark.usefixtures("tmp_path")
def test_default_caller_uses_startup_session_and_explicit_user(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "startup-session")
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user="devin").create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()
        )
    assert server.call_args.kwargs["default_caller"] == CallerIdentity(
        "startup-session", "devin"
    )


@pytest.mark.parametrize("session", ["../invalid", "invalid/session"])
@pytest.mark.usefixtures("tmp_path")
def test_default_caller_requires_valid_startup_session(
    monkeypatch: pytest.MonkeyPatch, session: str
) -> None:
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    with pytest.raises(typer.BadParameter, match="CLAUDE_CODE_SESSION_ID"):
        McpServerOptions(user="devin").create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()
        )


def test_default_caller_has_no_new_flag() -> None:
    runner = CliRunner()
    with patch.object(McpServerOptions, "_observed_server") as observed:
        result = runner.invoke(app, ["mcp", "--user", "devin"])
    assert result.exit_code == 0
    observed.return_value.run_stdio.assert_called_once_with(channel=False)
    result = runner.invoke(app, ["mcp", "--default-caller"])
    assert result.exit_code != 0
    assert "No such option" in result.output


@pytest.mark.usefixtures("tmp_path")
def test_explicit_user_gets_fresh_session_without_environment() -> None:
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        options = McpServerOptions(user="devin")
        options.create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()
        )
        first = server.call_args.kwargs["default_caller"]
        options.create_server(
            CliInvocation.repo_toggle(), YamlConfigFiles(), status_display()
        )
        second = server.call_args.kwargs["default_caller"]
    assert isinstance(first, CallerIdentity) and isinstance(second, CallerIdentity)
    assert first.agent_id == second.agent_id == "devin"
    assert first.session_id != second.session_id


@pytest.mark.usefixtures("tmp_path")
def test_inferred_default_user_does_not_enable_unstamped_calls() -> None:
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user=None).create_server(
            CliInvocation.repo_toggle(),
            YamlConfigFiles(),
            status_display(),
            default_user="devin",
        )
    assert server.call_args.kwargs["default_caller"] is None


@pytest.mark.parametrize("user", ["", "../invalid", "a" * 129])
def test_default_caller_rejects_invalid_explicit_users(user: str) -> None:
    with pytest.raises(typer.BadParameter, match="user handle"):
        CallerPolicy.for_launch(user)


async def test_session_setup_logs_no_identity(
    rig: DaemonRig, caplog: pytest.LogCaptureFixture
) -> None:
    owner = BiffConfig(
        user="private-login", display_name="Private Person", repo_name=REPO
    )
    held = await rig.client("private-login", config=owner, session_id="s-shared")
    await held.call("who")
    # A second user names the same session: biffd's refusal names its owner.
    intruder = await rig.client("intruder", session_id="s-shared", bound=False)

    with (
        caplog.at_level(logging.INFO, logger="biff"),
        pytest.raises(ToolError, match="already belongs to"),
    ):
        await intruder.call("who")

    # biffd's own log keeps the reason for its operator; this process's log is
    # what a person attaches to a report, and the tool error already says why.
    messages = [
        r.getMessage() for r in caplog.records if r.name.startswith("biff.server")
    ]
    assert any("biffd has not accepted this session" in m for m in messages)
    assert all("private-login" not in m and "Private Person" not in m for m in messages)


async def test_session_setup_with_the_feed_on_logs_no_other_users_words(
    rig: DaemonRig, caplog: pytest.LogCaptureFixture
) -> None:
    owner = BiffConfig(
        user="private-login", display_name="Private Person", repo_name=REPO
    )
    held = await rig.client("private-login", config=owner, session_id="s-shared")
    await held.call("who")
    intruder = await rig.client(
        "intruder", session_id="s-shared", bound=False, feed=True
    )

    with (
        caplog.at_level(logging.DEBUG, logger="biff"),
        pytest.raises(ToolError, match="already belongs to"),
    ):
        await intruder.call("who")
    for _ in range(300):  # the feed opens its own connection once bound
        if any(r.name == "biff.server.daemon_channel" for r in caplog.records):
            break
        await asyncio.sleep(0.01)

    feed = [r for r in caplog.records if r.name == "biff.server.daemon_channel"]
    assert feed, "the feed never logged its refusal"
    # This process's own log, messages and tracebacks formatted; biffd's log
    # (``biff.daemon``) is its operator's and keeps the reason.
    ours = "\n".join(
        caplog.handler.format(r)
        for r in caplog.records
        if r.name.startswith("biff.server")
    )
    assert "private-login" not in ours
    assert "Private Person" not in ours
    assert any("session_conflict" in r.getMessage() for r in feed)


@pytest.mark.usefixtures("tmp_path")
def test_factory_hands_the_cli_config_files_to_the_server_state() -> None:
    config_files = YamlConfigFiles()
    with patch("biff.server.mcp_assembly.ServerFactory.create_server") as server:
        McpServerOptions(user="rmh").create_server(
            CliInvocation.repo_toggle(), config_files, status_display()
        )
    assert server.call_args.args[0].config_files is config_files
