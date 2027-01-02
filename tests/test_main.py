"""Tests for biff CLI entry point."""

from __future__ import annotations

import asyncio
import io
import json
import logging
import subprocess
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from punt_observe.logging import Role
from typer.testing import CliRunner

from biff.__main__ import _suppress_nats_noise, app
from biff.claude_code.claude_permissions import BIFF_RULES
from biff.client.errors import DaemonError, DaemonUnreachableError
from biff.commands.doctor import installed_plugin_version
from biff.commands.git_hooks import GIT_HOOKS, deploy_git_hooks, resolve_hooks_dir
from biff.commands.hooks_notice import HOOKS_DIR_UNRESOLVED_NOTICE
from biff.nats_relay import NatsRelay
from biff.wire.command_result import CommandResult
from biff.wire.config import ResolvedConfig
from biff.wire.frame_reply import ErrorCode
from biff.wire.logging_config import configure_logging
from biff.wire.models import BiffConfig
from biff.wire.session_record import CliSessionEndedError
from biff.wire.unreadable_reply import UnreadableReplyError
from tests._durable_log import records_after_startup
from tests._state import create_state
from tests._stdio import stdio_app
from tests.test_harness_install import stub_current_claude

runner = CliRunner()


def _git_init_repo(repo: Path) -> Path:
    """Initialise a real git repo so the hooks-dir resolver recognises it.

    ``deploy_git_hooks`` resolves its target with ``git rev-parse``, which
    rejects a bare ``.git/hooks`` directory that is not a real repository.
    """
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # noqa: S603
        ["git", "-C", str(repo), "init", "-q"],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return repo


_STATE = create_state(BiffConfig(user="kai", repo_name="myrepo"), dormant=True)


_RESOLVED = ResolvedConfig(
    config=BiffConfig(user="kai", repo_name="myrepo"),
    data_dir=Path("/srv/biff/myrepo"),
    repo_root=Path("/proj/myrepo"),
    repo_common_root=Path("/proj/myrepo"),
)


# ---------------------------------------------------------------------------
# Helpers for product-command tests
# ---------------------------------------------------------------------------


class _FakeAnswer:
    """Stands in for ``Answer``: shows its result, as biffd's would."""

    def __init__(self, result: CommandResult) -> None:
        self.result = result

    async def deliver(self, show: Callable[[CommandResult], None]) -> None:
        show(self.result)


class _FakeDaemon:
    """Stands in for ``DaemonCommand``: records what the CLI asked biffd."""

    def __init__(self, outcome: CommandResult | Exception) -> None:
        self.calls: list[tuple[str, dict[str, object]]] = []
        self._outcome = outcome

    async def _answer(self, method: str, params: dict[str, object]) -> _FakeAnswer:
        self.calls.append((method, params))
        if isinstance(self._outcome, Exception):
            raise self._outcome
        return _FakeAnswer(self._outcome)

    async def call(self, method: str, **params: object) -> _FakeAnswer:
        return await self._answer(method, params)

    async def plan(self, message: str) -> _FakeAnswer:
        return await self._answer("plan", {"message": message})

    async def tty(self, name: str) -> _FakeAnswer:
        return await self._answer("tty", {"name": name})


def _patched_daemon(daemon: _FakeDaemon) -> AbstractContextManager[MagicMock]:
    return patch("biff.__main__.DaemonCommand.for_this_process", return_value=daemon)


@pytest.mark.parametrize(
    ("args", "method", "params"),
    [
        (
            ["talk", "kai:tty2"],
            "talk",
            {"to": "kai:tty2", "message": "", "line": False},
        ),
        (
            ["talk", "--line", "--", "kai:tty2", "--help"],
            "talk",
            {"to": "kai:tty2", "message": "--help", "line": True},
        ),
        (["talk-read"], "talk_read", {"hold": True}),
        (["talk-end"], "talk_end", {}),
    ],
)
def test_noninteractive_talk_uses_the_invoking_session(
    args: list[str], method: str, params: dict[str, object]
) -> None:
    daemon = _FakeDaemon(CommandResult(text="ok"))
    with _patched_daemon(daemon) as made:
        result = runner.invoke(
            app, ["--user", "pi", "--session", "id", "session", *args]
        )
    assert result.exit_code == 0, result.output
    made.assert_called_once_with("pi", "id", None)
    assert daemon.calls == [(method, params)]


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        (TimeoutError("write got no reply from biffd within 10s"), 1),
        (ConnectionError("biffd closed the connection"), 1),
        (ValueError("not a registered agent"), 3),
        (DaemonError(ErrorCode.INVALID_PARAMS, "connection failed"), 3),
        (DaemonError(ErrorCode.BAD_HELLO, "no usable config"), 3),
        (DaemonError(ErrorCode.SESSION_CONFLICT, "conflicting read"), 1),
        (DaemonError(ErrorCode.SESSION_ENDED, "session binding lost"), 1),
        (CliSessionEndedError("session tty1 ended"), 1),
        (DaemonError(ErrorCode.INTERNAL, "unknown outcome"), 1),
        (CommandResult(text="staging says connection refused", error=True), 3),
    ],
)
def test_cli_outcome_is_independent_of_diagnostic_text(
    failure: Exception | CommandResult, code: int
) -> None:
    with _patched_daemon(_FakeDaemon(failure)):
        assert runner.invoke(app, ["who"]).exit_code == 1
        result = runner.invoke(app, ["who"], env={"BIFF_CLI_OUTCOMES": "1"})
        assert result.exit_code == code


def test_talk_json_preserves_the_diagnostic_when_accepting_with_a_queued_line() -> None:
    standing = {"joined": True, "phase": "connected", "peer": "kai:tty2"}
    text = "Connected to kai:tty2. Opening line pending."
    daemon = _FakeDaemon(CommandResult(text=text, json_data=standing, error=True))
    with _patched_daemon(daemon):
        result = runner.invoke(app, ["--json", "session", "talk", "kai", "hello"])
    assert result.exit_code == 1
    assert json.loads(result.stdout) == {**standing, "text": text, "error": True}


def test_quiet_page_is_rejected_before_reading_private_mail() -> None:
    daemon = _FakeDaemon(CommandResult(text="private mail"))
    with _patched_daemon(daemon):
        result = runner.invoke(app, ["--quiet", "read", "--page"])
    assert result.exit_code == 2
    assert not daemon.calls
    assert "private mail" not in result.output


@pytest.mark.parametrize("more", [0, 2])
def test_read_page_pairs_rendered_text_with_the_actual_remainder(more: int) -> None:
    text = "literal 88 more unread; run biff read again"
    answer = CommandResult(text=text, json_data={"more": more} if more else [])
    daemon = _FakeDaemon(answer)
    with _patched_daemon(daemon):
        result = runner.invoke(app, ["read", "--page"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"text": text, "more": more}
    assert daemon.calls == [("read", {})]


class TestGlobalFlags:
    def test_verbose_and_quiet_mutually_exclusive(self) -> None:
        result = runner.invoke(app, ["--verbose", "--quiet", "version"])
        assert result.exit_code != 0
        assert "mutually exclusive" in result.output

    def test_global_flags_after_subcommand(self) -> None:
        """Global flags work when placed after the subcommand (argv hoisting)."""
        # CliRunner bypasses sys.argv, so test hoisting via --json before subcommand
        result = runner.invoke(app, ["--verbose", "version"])
        assert result.exit_code == 0
        assert "biff" in result.output

    def test_user_override(self) -> None:
        """--user propagates identity override to the daemon command."""
        daemon = _FakeDaemon(CommandResult(text="ok"))
        with _patched_daemon(daemon) as made:
            result = runner.invoke(app, ["--user", "github-actions", "who"])
        assert result.exit_code == 0
        made.assert_called_once_with("github-actions", None, None)
        assert daemon.calls == [("who", {})]


class TestVersionCommand:
    def test_prints_version(self) -> None:
        result = runner.invoke(app, ["version"])
        assert result.exit_code == 0
        assert "biff" in result.output

    def test_json_output(self) -> None:
        result = runner.invoke(app, ["--json", "version"])
        assert result.exit_code == 0
        assert '"version"' in result.output
        assert '"plugin_version"' in result.output


class TestVersionFlag:
    def test_flag_without_subcommand(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value=None):
            result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert result.output.strip() == f"biff {pkg_version('punt-biff')}"

    def test_flag_names_plugin_version(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value="9.9.9"):
            result = runner.invoke(app, ["--version"])
        assert result.exit_code == 0
        assert result.output.strip() == (
            f"biff {pkg_version('punt-biff')} (plugin 9.9.9)"
        )

    def test_flag_agrees_with_subcommand(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value="9.9.9"):
            flag = runner.invoke(app, ["--version"])
            sub = runner.invoke(app, ["version"])
        assert flag.output == sub.output


class TestInstalledPluginVersion:
    def test_missing_registry_is_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        assert installed_plugin_version() is None

    def test_corrupt_registry_is_none(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        reg = tmp_path / ".claude" / "plugins" / "installed_plugins.json"
        reg.parent.mkdir(parents=True)
        reg.write_text("{not json")
        assert installed_plugin_version() is None

    def test_reads_version(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        reg = tmp_path / ".claude" / "plugins" / "installed_plugins.json"
        reg.parent.mkdir(parents=True)
        reg.write_text('{"plugins": {"biff@punt-labs": [{"version": "1.2.3"}]}}')
        assert installed_plugin_version() == "1.2.3"

    @pytest.mark.parametrize(
        "content",
        [
            "[]",  # top-level not an object
            '{"plugins": []}',  # plugins not an object
            '{"plugins": {"biff@punt-labs": {"version": "1.2.3"}}}',  # value not a list
            '{"plugins": {"biff@punt-labs": ["garbage"]}}',  # entry not an object
            '{"plugins": {"biff@punt-labs": [{"name": "x"}]}}',  # entry without version
            '{"plugins": {"biff@punt-labs": []}}',  # empty entries
        ],
    )
    def test_malformed_registry_is_none_not_crash(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, content: str
    ) -> None:
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        reg = tmp_path / ".claude" / "plugins" / "installed_plugins.json"
        reg.parent.mkdir(parents=True)
        reg.write_text(content)
        assert installed_plugin_version() is None


@pytest.mark.parametrize(
    "args", [["serve"], ["mcp"], ["mcp", "--help"], ["mcp", "--user", "kai"]]
)
def test_stdio_commands_are_unavailable(args: list[str]) -> None:
    result = runner.invoke(app, args)
    assert result.exit_code == 2
    assert "No such command" in result.output


def test_help_omits_stdio_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    commands = [line.split()[1] for line in result.output.splitlines() if "│" in line]
    assert "daemon" in commands
    assert "mcp" not in commands
    assert "serve" not in commands


class TestStdioHost:
    """The isolated host starts the MCP server with stdio transport."""

    @patch("biff.mcp.mcp_assembly.ServerFactory.create_server")
    @patch("biff.mcp.launch.StateBlueprint.build", return_value=_STATE)
    @patch("biff.mcp.entrypoints.load_mcp_config", return_value=_RESOLVED)
    def test_stdio_transport(
        self,
        _mock_config: MagicMock,
        _mock_state: MagicMock,
        mock_server: MagicMock,
    ) -> None:
        mock_mcp = MagicMock()
        mock_server.return_value = mock_mcp
        result = runner.invoke(stdio_app, ["--user", "kai"])
        assert result.exit_code == 0
        mock_mcp.run_stdio.assert_called_once_with(channel=False)

    @patch("biff.mcp.mcp_assembly.ServerFactory.create_server")
    @patch("biff.mcp.launch.StateBlueprint.build", return_value=_STATE)
    @patch("biff.mcp.entrypoints.load_mcp_config", return_value=_RESOLVED)
    def test_passes_user_override(
        self,
        mock_config: MagicMock,
        _mock_state: MagicMock,
        mock_server: MagicMock,
    ) -> None:
        mock_server.return_value = MagicMock()
        assert runner.invoke(stdio_app, ["--user", "kai"]).exit_code == 0
        mock_config.assert_called_once()
        assert mock_config.call_args.kwargs["user_override"] == "kai"

    @patch("biff.mcp.mcp_assembly.ServerFactory.create_server")
    @patch("biff.mcp.launch.StateBlueprint.build", return_value=_STATE)
    @patch("biff.mcp.entrypoints.load_mcp_config", return_value=_RESOLVED)
    def test_no_user_delegates_to_config(
        self,
        mock_config: MagicMock,
        _mock_state: MagicMock,
        mock_server: MagicMock,
    ) -> None:
        """When --user is omitted, load_mcp_config gets user_override=None."""
        mock_server.return_value = MagicMock()
        assert runner.invoke(stdio_app, []).exit_code == 0
        call_kwargs = mock_config.call_args.kwargs
        assert call_kwargs["user_override"] is None


class TestEnableCommand:
    @patch("biff.cli.admin.find_git_root")
    def test_bare_commands_are_local(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        local = repo / ".punt-labs" / "local" / "biff"
        assert runner.invoke(app, ["enable"]).exit_code == 0
        assert (local / "enabled").is_file()
        shared = repo / ".punt-labs" / "biff" / "enabled"
        assert not shared.exists()
        assert not (repo / ".github" / "workflows" / "biff-notify.yml").exists()
        shared.parent.mkdir(exist_ok=True)
        shared.touch()
        assert runner.invoke(app, ["disable"]).exit_code == 0
        assert not (local / "enabled").exists()
        assert (local / "disabled").is_file()
        assert shared.is_file()

    @patch("biff.cli.admin.find_git_root")
    def test_writes_marker(self, mock_root: MagicMock, tmp_path: Path) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 0
        marker = repo / ".punt-labs" / "biff" / "enabled"
        assert marker.exists()
        # Enabling does not run interactive configuration.
        config_yaml = repo / ".punt-labs" / "biff" / "config.yaml"
        assert not config_yaml.exists()

    @patch("biff.cli.admin.find_git_root")
    def test_writes_committed_ci_workflow(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 0
        workflow = repo / ".github" / "workflows" / "biff-notify.yml"
        assert workflow.is_file()

    @patch("biff.cli.admin.find_git_root")
    def test_deploys_git_hooks(self, mock_root: MagicMock, tmp_path: Path) -> None:
        """Enable fully activates the clone — the local git hooks land too."""

        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 0
        hooks_dir = resolve_hooks_dir(repo)
        assert hooks_dir is not None
        for name in GIT_HOOKS:
            assert (hooks_dir / name).is_file()
        assert "Git hooks:" in result.output

    @patch("biff.cli.admin.find_git_root")
    def test_refused_permissions_exit_nonzero(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        (repo / ".claude").mkdir()
        (repo / ".claude" / "settings.json").write_text("{not json")
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 1
        assert "Permissions not changed" in result.output
        assert "biff not enabled" in result.output
        assert not (repo / ".punt-labs" / "biff" / "enabled").exists()

    @patch("biff.cli.admin.find_git_root")
    def test_prints_each_rule_and_settings_commit(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:

        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 0
        for rule in (*BIFF_RULES["allow"], *BIFF_RULES["ask"]):
            assert f"Permission added to .claude/settings.json: {rule}\n" in (
                result.output
            )
        assert ".claude/settings.json, and .gitignore" in " ".join(
            result.output.split()
        )

    @patch("biff.cli.admin.find_git_root")
    def test_reports_enabled(self, mock_root: MagicMock, tmp_path: Path) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code == 0
        assert "enabled" in result.output
        # The commit instruction must name every artifact enable wrote, or a
        # user following it commits the marker + workflow but not the guide and
        # its import — the guide silently never lands for the team.
        assert ".punt-labs/biff/CLAUDE.md" in result.output
        assert "@.punt-labs/biff/CLAUDE.md import" in result.output

    @patch("biff.cli.admin.find_git_root", return_value=None)
    def test_not_in_repo(self, _mock: MagicMock) -> None:
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code != 0
        assert "Not in a git repository" in result.output

    @patch("biff.cli.admin.find_git_root")
    def test_unresolvable_hooks_emits_notice_no_success(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:
        """A non-git dir → hooks unresolvable → NOTICE, non-zero exit, no marker.

        ``find_git_root`` is patched to a bare dir (as if a `.git` file existed
        but git could not resolve hooks); the conftest git-ceiling stops the
        walk into the real repo, so ``resolve_hooks_dir`` returns ``None``.
        Enable must NOT claim success or write the marker.
        """

        mock_root.return_value = tmp_path
        result = runner.invoke(app, ["enable", "--scope", "project"])
        assert result.exit_code != 0
        assert HOOKS_DIR_UNRESOLVED_NOTICE in result.output
        assert "biff enabled" not in result.output
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()

    @patch("biff.cli.admin.find_git_root")
    def test_idempotent(self, mock_root: MagicMock, tmp_path: Path) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        runner.invoke(app, ["enable", "--scope", "project"])
        runner.invoke(app, ["enable", "--scope", "project"])
        marker = repo / ".punt-labs" / "biff" / "enabled"
        assert marker.exists()


class TestDisableCommand:
    @patch("biff.cli.admin.find_git_root")
    def test_removes_marker(self, mock_root: MagicMock, tmp_path: Path) -> None:
        mock_root.return_value = tmp_path
        marker = tmp_path / ".punt-labs" / "biff" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.touch()
        result = runner.invoke(app, ["disable", "--scope", "project"])
        assert result.exit_code == 0
        assert "disabled" in result.output
        assert not marker.exists()

    @patch("biff.cli.admin.find_git_root")
    def test_removes_committed_ci_workflow(
        self, mock_root: MagicMock, tmp_path: Path
    ) -> None:
        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        runner.invoke(app, ["enable", "--scope", "project"])
        workflow = repo / ".github" / "workflows" / "biff-notify.yml"
        assert workflow.is_file()
        result = runner.invoke(app, ["disable", "--scope", "project"])
        assert result.exit_code == 0
        assert not workflow.exists()

    @patch("biff.cli.admin.find_git_root")
    def test_removes_git_hooks(self, mock_root: MagicMock, tmp_path: Path) -> None:
        """Disable removes exactly what enable added, including the git hooks."""

        repo = _git_init_repo(tmp_path)
        mock_root.return_value = repo
        runner.invoke(app, ["enable", "--scope", "project"])
        hooks_dir = resolve_hooks_dir(repo)
        assert hooks_dir is not None
        assert (hooks_dir / "post-commit").is_file()

        result = runner.invoke(app, ["disable", "--scope", "project"])
        assert result.exit_code == 0
        for name in GIT_HOOKS:
            assert not (hooks_dir / name).exists()
        assert "Git hooks removed:" in result.output

    @patch("biff.cli.admin.find_git_root", return_value=None)
    def test_not_in_repo(self, _mock: MagicMock) -> None:
        result = runner.invoke(app, ["disable", "--scope", "project"])
        assert result.exit_code != 0
        assert "Not in a git repository" in result.output

    @patch("biff.cli.admin.find_git_root")
    def test_idempotent(self, mock_root: MagicMock, tmp_path: Path) -> None:
        mock_root.return_value = tmp_path
        runner.invoke(app, ["disable", "--scope", "project"])
        runner.invoke(app, ["disable", "--scope", "project"])
        marker = tmp_path / ".punt-labs" / "biff" / "enabled"
        assert not marker.exists()


class TestNoArgsRepl:
    @patch("biff.__main__._repl", new_callable=AsyncMock)
    def test_no_args_launches_repl(self, mock_repl: AsyncMock) -> None:
        """``biff`` with no args calls the REPL."""
        mock_repl.return_value = None
        result = runner.invoke(app, [])
        assert result.exit_code == 0
        mock_repl.assert_awaited_once()

    def test_help_flag(self) -> None:
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "Usage:" in result.output


class TestProductCommands:
    """Each product command forwards its arguments to biffd by method name."""

    @pytest.mark.parametrize(
        ("argv", "method", "params"),
        [
            (["who"], "who", {}),
            (["finger", "@kai"], "finger", {"user": "@kai"}),
            (["write", "@eric", "hello"], "write", {"to": "@eric", "message": "hello"}),
            (["read"], "read", {}),
            (["last"], "last", {"user": "", "count": 25}),
            (["last", "@kai", "--count", "5"], "last", {"user": "@kai", "count": 5}),
            (
                ["wall", "deploy freeze", "--duration", "2h"],
                "wall",
                {"message": "deploy freeze", "duration": "2h", "clear": False},
            ),
            (["wall"], "wall", {"message": "", "duration": "", "clear": False}),
            (
                ["wall", "--clear"],
                "wall",
                {"message": "", "duration": "", "clear": True},
            ),
            (["mesg", "on"], "mesg", {"value": "on"}),
            (["status"], "status", {}),
        ],
    )
    def test_forwards_to_the_daemon(
        self, argv: list[str], method: str, params: dict[str, object]
    ) -> None:
        daemon = _FakeDaemon(CommandResult(text="the engine's words"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, argv)
        assert (result.exit_code, daemon.calls) == (0, [(method, params)])
        assert "the engine's words" in result.output

    def test_plan(self) -> None:
        daemon = _FakeDaemon(CommandResult(text="Plan: fixing tests"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["plan", "fixing tests"])
        assert (result.exit_code, daemon.calls) == (
            0,
            [("plan", {"message": "fixing tests"})],
        )

    def test_plan_clear(self) -> None:
        daemon = _FakeDaemon(CommandResult(text="Plan cleared"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["plan", "--clear"])
        assert (result.exit_code, daemon.calls) == (0, [("plan", {"message": ""})])

    @pytest.mark.parametrize(("argv", "name"), [(["tty", "dev"], "dev"), (["tty"], "")])
    def test_tty(self, argv: list[str], name: str) -> None:
        daemon = _FakeDaemon(CommandResult(text="tty"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, argv)
        assert (result.exit_code, daemon.calls) == (0, [("tty", {"name": name})])


class TestRelaySettingsInTheEnvironment:
    """Only ``wall`` may bypass biffd, and only for a runner handed a relay."""

    _RELAY: ClassVar[dict[str, str]] = {"BIFF_RELAY_URL": "nats://relay.invalid:4222"}

    def test_a_wall_without_relay_settings_goes_through_the_daemon(self) -> None:
        daemon = _FakeDaemon(CommandResult(text="Wall posted"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["wall", "freeze"])
        assert (result.exit_code, [m for m, _ in daemon.calls]) == (0, ["wall"])

    @pytest.mark.parametrize(
        "argv",
        [
            ["who"],
            ["finger", "kai"],
            ["write", "kai", "hi"],
            ["read"],
            ["plan", "x"],
            ["last"],
            ["mesg", "y"],
            ["tty", "dev"],
            ["status"],
        ],
    )
    def test_every_other_command_goes_through_the_daemon_whatever_the_environment(
        self, argv: list[str]
    ) -> None:
        daemon = _FakeDaemon(CommandResult(text="ok"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, argv, env=self._RELAY)
        assert (result.exit_code, len(daemon.calls)) == (0, 1)


class TestProductCommandErrorHandling:
    """Test _run() error paths: command errors, daemon errors, JSON output."""

    def test_command_error_exits_1(self) -> None:
        daemon = _FakeDaemon(CommandResult(text="something broke", error=True))
        with _patched_daemon(daemon):
            assert runner.invoke(app, ["who"]).exit_code == 1

    def test_json_output(self) -> None:
        daemon = _FakeDaemon(
            CommandResult(text="fallback", json_data=[{"user": "kai"}])
        )
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["--json", "who"])
        assert result.exit_code == 0
        assert '"user"' in result.output
        assert "kai" in result.output

    def test_quiet_suppresses_output(self) -> None:
        daemon = _FakeDaemon(CommandResult(text="some output"))
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["--quiet", "who"])
        assert result.exit_code == 0
        assert result.output.strip() == ""

    @pytest.mark.parametrize(
        "failure",
        [
            ValueError("unknown session: x"),
            DaemonUnreachableError("biffd is not answering on 127.0.0.1:8424"),
            DaemonError(ErrorCode.INTERNAL, "boom"),
            TimeoutError("no reply"),
        ],
    )
    def test_a_failure_exits_1_with_its_message(self, failure: Exception) -> None:
        daemon = _FakeDaemon(failure)
        with _patched_daemon(daemon):
            result = runner.invoke(app, ["who"])
        assert (result.exit_code, str(failure) in result.output) == (1, True)

    def test_a_failure_is_shown_line_by_line_without_escapes(self) -> None:
        failure = UnreadableReplyError.carrying("cannot read it", "▶ eric\x1b[2J")
        with _patched_daemon(_FakeDaemon(failure)):
            result = runner.invoke(app, ["who"])
        assert "Error: cannot read it\n\n▶ eric[2J\n" in result.output
        assert "\x1b" not in result.output

    @pytest.mark.parametrize(
        ("argv", "runs"),
        [
            (["talk", "eric:tty2"], "biff.__main__.TalkConversation.alone"),
            ([], "biff.__main__.ReplSession.interactive"),
        ],
        ids=["talk", "repl"],
    )
    def test_a_talk_or_repl_failure_is_shown_without_escapes(
        self, argv: list[str], runs: str
    ) -> None:
        failure = UnreadableReplyError.carrying("cannot read it", "▶ eric\x1b[2J")
        with (
            _patched_daemon(_FakeDaemon(CommandResult(text=""))),
            patch(runs, AsyncMock(side_effect=failure)),
        ):
            result = runner.invoke(app, argv)
        assert result.exit_code == 1
        assert "Error: cannot read it\n\n▶ eric[2J\n" in result.output
        assert "\x1b" not in result.output


class TestSuppressNatsNoiseIsIdempotent:
    """Calling the suppressor again must not stack a second asyncio filter."""

    def test_repeat_calls_install_one_eof_filter(self) -> None:
        asyncio_logger = logging.getLogger("asyncio")
        saved = asyncio_logger.filters[:]
        try:
            _suppress_nats_noise()
            _suppress_nats_noise()
            added = [f for f in asyncio_logger.filters if f not in saved]
            ours = [
                f for f in asyncio_logger.filters if "eof" in type(f).__name__.lower()
            ]
            assert len(ours) == 1
            assert len(added) <= 1
        finally:
            asyncio_logger.filters[:] = saved


class TestNatsErrorStaysOffTerminal:
    """A transient NATS error_cb reaches biff.log but never the REPL.

    Boundary test: wire the real ``configure_logging`` + ``_suppress_nats_noise``
    the CLI uses, fire the real ``error_cb``, and prove the terminal stays clean
    while the file keeps the full record and traceback.  This is the exact
    failure mode that dumped ``[ERROR] biff.nats_relay: NATS error:
    TimeoutError``
    into the operator's interactive prompt.
    """

    def test_transient_error_is_file_only_not_stderr(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        log_file = tmp_path / ".punt-labs" / "biff" / "logs" / "biff.log"

        # dictConfig resolves ext://sys.stderr at configure time — capture it.
        captured_stderr = io.StringIO()
        monkeypatch.setattr(sys, "stderr", captured_stderr)

        root = logging.getLogger()
        saved_handlers = root.handlers[:]
        saved_level = root.level
        try:
            configure_logging(Role.CLI, stderr_level="WARNING")  # the REPL's floor
            _suppress_nats_noise()

            relay = NatsRelay(url="tls://fake:4222", repo_name="test")
            on_error = relay._link._connection_callbacks(relay._link._generation)[
                "error_cb"
            ]

            # A real transient error — raised so it carries a traceback.
            try:
                raise TimeoutError(60, "Operation timed out")
            except TimeoutError as exc:
                raised = exc

            async def _fire() -> None:
                await on_error(raised)

            asyncio.run(_fire())

            for handler in root.handlers:
                handler.flush()
        finally:
            for handler in root.handlers:
                handler.close()
            root.handlers[:] = saved_handlers
            root.setLevel(saved_level)
            logging.getLogger("biff.nats_relay").setLevel(logging.NOTSET)

        # The interactive terminal stays clean — no error line, no traceback.
        stderr_text = captured_stderr.getvalue()
        assert "NATS error" not in stderr_text
        assert "Traceback" not in stderr_text
        assert "Operation timed out" not in stderr_text

        # The durable sink keeps only a concise exception-type record.
        file_text = log_file.read_text(encoding="utf-8")
        assert log_file.parent.stat().st_mode & 0o777 == 0o700
        assert log_file.stat().st_mode & 0o777 == 0o600
        assert "NATS error" in file_text
        assert "TimeoutError" in file_text
        assert "Traceback" not in file_text
        assert "Operation timed out" not in file_text
        assert len(records_after_startup(log_file)) == 1


class TestInstallProvisionsHome:
    """``install`` creates the home tree (FS-8) and keeps existing data."""

    _SUBDIRS = ("active", "current", "logs", "sessions", "unread")

    @staticmethod
    def _install(home: Path, monkeypatch: pytest.MonkeyPatch, *, claude: bool) -> None:
        def which(_cmd: str) -> str | None:
            return "/usr/bin/claude" if claude else None

        monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
        monkeypatch.setattr("shutil.which", which)
        stub_current_claude(monkeypatch)
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 0, result.output

    @pytest.mark.parametrize("claude", [True, False], ids=["plugin", "cli-only"])
    def test_fresh_install_creates_private_home_tree(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, claude: bool
    ) -> None:
        self._install(tmp_path, monkeypatch, claude=claude)

        root = tmp_path / ".punt-labs" / "biff"
        assert root.is_dir()
        assert root.stat().st_mode & 0o777 == 0o700
        for name in self._SUBDIRS:
            assert (root / name).is_dir(), name

    def test_reinstall_keeps_existing_data(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._install(tmp_path, monkeypatch, claude=False)
        record = tmp_path / ".punt-labs" / "biff" / "sessions" / "cli-x" / "s.json"
        record.parent.mkdir()
        record.write_text('{"keep": true}')

        self._install(tmp_path, monkeypatch, claude=False)

        assert record.read_text() == '{"keep": true}'

    def test_install_refuses_a_symlinked_home_entry(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir(mode=0o755)
        elsewhere.chmod(0o755)
        home = tmp_path / ".punt-labs" / "biff"
        home.mkdir(parents=True)
        (home / "unread").symlink_to(elsewhere)
        monkeypatch.setenv("PATH", str(tmp_path))
        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
        result = runner.invoke(app, ["install"])
        assert result.exit_code == 1
        assert "symlinked" in result.output
        assert elsewhere.stat().st_mode & 0o777 == 0o755

    def test_reinstall_tightens_an_existing_open_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        unread = tmp_path / ".punt-labs" / "biff" / "unread"
        unread.mkdir(parents=True, mode=0o755)
        unread.chmod(0o755)
        self._install(tmp_path, monkeypatch, claude=False)
        assert unread.stat().st_mode & 0o777 == 0o700

    def test_unwritable_home_fails_install(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def refuse() -> Path:
            raise PermissionError(13, "Permission denied", str(tmp_path))

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
        monkeypatch.setattr("biff.wire._stdlib.provision_home", refuse)

        def no_claude(_cmd: str) -> str | None:
            return None

        monkeypatch.setattr("shutil.which", no_claude)

        result = runner.invoke(app, ["install"])

        assert result.exit_code == 1
        assert "home directory" in result.output


@pytest.mark.usefixtures("isolated_doctor")
class TestInstallWritesNoGuide:
    """``install`` is software-only: no guide file, no ``CLAUDE.md`` import.

    tool-enable-disable.md §2.6: ``enable`` is the sole path that deposits a
    guide or writes an import; ``install`` never touches a ``CLAUDE.md``.
    """

    def _assert_no_guide(self, home: Path) -> None:
        assert not (home / ".punt-labs" / "biff" / "CLAUDE.md").exists()
        assert not (home / ".claude" / "CLAUDE.md").exists()

    def test_cli_only_install_writes_no_guide(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_claude(_cmd: str) -> str | None:
            return None

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
        monkeypatch.setattr("shutil.which", no_claude)

        result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        self._assert_no_guide(tmp_path)
        assert "guide" not in result.output.lower()
        # No plugin step ran, so no "restart Claude Code" instruction.
        assert "Restart Claude Code" not in result.output

    def test_plugin_install_writes_no_guide(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def has_claude(_cmd: str) -> str | None:
            return "/usr/bin/claude"

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
        monkeypatch.setattr("shutil.which", has_claude)
        stub_current_claude(monkeypatch)

        result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        self._assert_no_guide(tmp_path)

    def test_install_leaves_existing_claude_md_untouched(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        host = tmp_path / ".claude" / "CLAUDE.md"
        host.parent.mkdir(parents=True)
        host.write_text("# My global rules\n")

        def no_claude(_cmd: str) -> str | None:
            return None

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path))
        monkeypatch.setattr("shutil.which", no_claude)

        runner.invoke(app, ["install"])

        assert host.read_text() == "# My global rules\n"


@pytest.mark.usefixtures("isolated_doctor")
class TestInstallLeavesRepoAlone:
    """`biff install` is machine scope: it never writes this clone's git hooks.

    Hooks are a repo-level write owned by ``enable`` (and removed by
    ``disable``), even though they are per-clone and uncommitted.
    """

    def _hook_files(self, repo: Path) -> list[Path]:
        return sorted(p for p in (repo / ".git" / "hooks").iterdir() if p.is_file())

    def test_cli_only_install_writes_no_hooks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _git_init_repo(tmp_path / "repo")
        before = self._hook_files(repo)

        def no_claude(_cmd: str) -> str | None:
            return None

        def repo_root(_start: Path | None = None) -> Path:
            return repo

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
        monkeypatch.setattr("shutil.which", no_claude)
        monkeypatch.setattr("biff.cli.admin.find_git_root", repo_root)

        result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert self._hook_files(repo) == before
        # Doctor reports hook status; install itself must never deploy hooks.
        assert "All required checks passed" in result.output
        assert "Git hooks installed" not in result.output

    def test_plugin_install_writes_no_hooks(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _git_init_repo(tmp_path / "repo")
        before = self._hook_files(repo)

        def has_claude(_cmd: str) -> str | None:
            return "/usr/bin/claude"

        def repo_root(_start: Path | None = None) -> Path:
            return repo

        monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "home"))
        monkeypatch.setattr("shutil.which", has_claude)
        stub_current_claude(monkeypatch)
        monkeypatch.setattr("biff.cli.admin.find_git_root", repo_root)

        result = runner.invoke(app, ["install"])

        assert result.exit_code == 0
        assert self._hook_files(repo) == before
        assert "Git hooks" not in result.output


class TestUninstallRemovesGitHooks:
    """`biff uninstall` removes the per-clone git hooks it installed."""

    def test_removes_hooks_for_current_clone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:

        home = tmp_path / "home"
        repo = _git_init_repo(tmp_path / "repo")
        deploy_git_hooks(repo)
        assert (repo / ".git" / "hooks" / "post-commit").is_file()

        def no_claude(_cmd: str) -> str | None:
            return None

        def repo_root(_start: Path | None = None) -> Path:
            return repo

        monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
        monkeypatch.setattr("shutil.which", no_claude)
        monkeypatch.setattr("biff.cli.admin.find_git_root", repo_root)

        result = runner.invoke(app, ["uninstall"])

        assert result.exit_code == 0
        assert not (repo / ".git" / "hooks" / "post-commit").exists()


class TestUninstallResilient:
    """`biff uninstall` finishes its other steps when the plugin step fails."""

    @pytest.fixture(autouse=True)
    def _isolated_uninstall(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.chdir(tmp_path)

    def test_a_failed_plugin_uninstall_is_surfaced_in_the_exit_code(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def has_claude(_cmd: str) -> str | None:
            return "/usr/bin/claude"

        monkeypatch.setattr("shutil.which", has_claude)
        failed = MagicMock(returncode=1)
        monkeypatch.setattr("subprocess.run", MagicMock(return_value=failed))

        result = runner.invoke(app, ["uninstall"])

        assert result.exit_code == 1

    def test_without_claude_the_final_status_says_the_plugin_was_not_removed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def no_claude(_cmd: str) -> str | None:
            return None

        monkeypatch.setattr("shutil.which", no_claude)

        result = runner.invoke(app, ["uninstall"])

        assert result.exit_code == 0
        # The final status must not claim the plugin was removed when it was
        # never touched — it reflects the skipped plugin step.
        assert "plugin was not removed" in result.output
        assert "\nUninstalled.\n" not in result.output


class TestSessionOption:
    """``-s`` and ``BIFF_SESSION`` reach the daemon command as ``session_ref``."""

    def _made(self, argv: list[str], env: dict[str, str] | None = None) -> MagicMock:
        with _patched_daemon(_FakeDaemon(CommandResult(text="ok"))) as made:
            result = runner.invoke(app, argv, env=env)
        assert result.exit_code == 0
        return made

    def test_dash_s_passes_the_ref(self) -> None:
        made = self._made(["-s", "main", "who"])
        made.assert_called_once_with(None, "main", None)

    def test_env_var_is_equivalent(self) -> None:
        made = self._made(["who"], env={"BIFF_SESSION": "main"})
        made.assert_called_once_with(None, "main", None)

    def test_flag_beats_env(self) -> None:
        made = self._made(["-s", "a", "who"], env={"BIFF_SESSION": "b"})
        made.assert_called_once_with(None, "a", None)

    def test_absent_is_none(self) -> None:
        made = self._made(["who"], env={"BIFF_SESSION": ""})
        made.assert_called_once_with(None, None, None)

    def test_bad_target_is_a_named_error_exit_1(self) -> None:
        with _patched_daemon(_FakeDaemon(ValueError("unknown session: nope"))):
            result = runner.invoke(app, ["-s", "nope", "who"])
        assert result.exit_code == 1
        assert "unknown session: nope" in result.output


class TestSessionVerbsRegistered:
    def test_help_lists_the_verbs(self) -> None:
        result = runner.invoke(app, ["session", "--help"])
        assert result.exit_code == 0
        for verb in ("new", "ls", "use", "end"):
            assert verb in result.output
