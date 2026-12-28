"""Tests for the root flags that go before the subcommand."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import typer
from typer.testing import CliRunner

from biff.__main__ import app
from biff.cli.global_options import GlobalOptions
from biff.wire.command_result import CommandResult

runner = CliRunner()

_QUIET = {
    "json_flag": False,
    "verbose": False,
    "quiet": False,
    "user": None,
    "session": None,
    "no_telemetry": False,
}


def _patched_daemon() -> MagicMock:
    answer = MagicMock()
    answer.result = CommandResult(text="ok")
    answer.deliver = AsyncMock()
    daemon = MagicMock()
    daemon.call = AsyncMock(return_value=answer)
    return daemon


class TestFromValues:
    def test_defaults(self) -> None:
        options = GlobalOptions.from_values(_QUIET)
        assert options == GlobalOptions(
            json_output=False,
            verbose=False,
            quiet=False,
            user=None,
            session=None,
            no_telemetry=False,
        )

    def test_verbose_and_quiet_are_mutually_exclusive(self) -> None:
        with pytest.raises(typer.BadParameter, match="mutually exclusive"):
            GlobalOptions.from_values({**_QUIET, "verbose": True, "quiet": True})

    def test_empty_session_means_no_session(self) -> None:
        options = GlobalOptions.from_values({**_QUIET, "session": ""})
        assert options.session is None


class TestFromContext:
    def test_without_the_root_callback_nothing_is_stored(self) -> None:
        ctx = typer.Context(typer.main.get_command(app))
        with pytest.raises(TypeError, match="no global options stored"):
            GlobalOptions.from_context(ctx)


class TestRootFlags:
    def test_help_lists_every_flag(self) -> None:
        output = runner.invoke(app, ["--help"]).output
        for flag in (
            "--json",
            "--verbose",
            "--quiet",
            "--user",
            "--session",
            "--no-telemetry",
            "--version",
        ):
            assert flag in output

    def test_help_carries_each_flag_description(self) -> None:
        output = " ".join(runner.invoke(app, ["--help"]).output.split())
        for words in (
            "Output JSON instead",
            "Debug logging to stderr",
            "Suppress product command",
            "Run as this user",
            "Run as this session",
            "Disable usage capture",
            "Print the package and plugin versions",
        ):
            assert words in output

    def test_session_flag_reaches_the_daemon_command(self) -> None:
        with patch(
            "biff.__main__.DaemonCommand.for_this_process",
            return_value=_patched_daemon(),
        ) as made:
            result = runner.invoke(app, ["--session", "tty3", "who"])
        assert result.exit_code == 0
        made.assert_called_once_with(None, "tty3", None)

    def test_session_from_environment(self) -> None:
        with patch(
            "biff.__main__.DaemonCommand.for_this_process",
            return_value=_patched_daemon(),
        ) as made:
            result = runner.invoke(app, ["who"], env={"BIFF_SESSION": "tty7"})
        assert result.exit_code == 0
        made.assert_called_once_with(None, "tty7", None)

    def test_json_flag_reaches_the_version_command(self) -> None:
        result = runner.invoke(app, ["--json", "version"])
        assert '"plugin_version"' in result.output

    def test_quiet_flag_reaches_the_result_printer(self) -> None:
        daemon = _patched_daemon()
        with (
            patch("biff.__main__.DaemonCommand.for_this_process", return_value=daemon),
            patch("biff.__main__.ResultPrinter") as printer,
        ):
            runner.invoke(app, ["--quiet", "who"])
        printer.assert_called_once_with(json_output=False, quiet=True, page=False)

    def test_version_flag_prints_and_exits(self) -> None:
        result = runner.invoke(app, ["--version"])
        assert result.output.startswith("biff ")
