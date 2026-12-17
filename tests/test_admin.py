"""Tests for the administrative subcommands."""

from __future__ import annotations

from importlib.metadata import version as pkg_version
from unittest.mock import patch

import pytest
import typer

from biff.cli.admin import AdminCommands
from biff.wire.marker_paths import Scope


class TestVersion:
    def test_line_without_a_plugin(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value=None):
            assert AdminCommands.version_line() == f"biff {pkg_version('punt-biff')}"

    def test_line_with_a_plugin(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value="9.9.9"):
            line = AdminCommands.version_line()
        assert line == f"biff {pkg_version('punt-biff')} (plugin 9.9.9)"

    def test_payload_names_both_versions(self) -> None:
        with patch("biff.cli.admin.installed_plugin_version", return_value="9.9.9"):
            payload = AdminCommands.version_payload()
        assert payload == {
            "version": pkg_version("punt-biff"),
            "plugin_version": "9.9.9",
        }

    def test_unset_eager_flag_does_not_exit(self) -> None:
        AdminCommands.print_version_and_exit(value=False)

    def test_set_eager_flag_exits(self) -> None:
        with pytest.raises(typer.Exit):
            AdminCommands.print_version_and_exit(value=True)


class TestOutsideARepository:
    def test_disable_refuses(self) -> None:
        with (
            patch("biff.cli.admin.find_git_root", return_value=None),
            pytest.raises(SystemExit, match="Not in a git repository"),
        ):
            AdminCommands.disable(None, Scope.LOCAL, opt_out=False)

    def test_enable_refuses(self) -> None:
        with (
            patch("biff.cli.admin.find_git_root", return_value=None),
            pytest.raises(SystemExit, match="Not in a git repository"),
        ):
            AdminCommands.enable(
                None,
                Scope.LOCAL,
                refresh=False,
                clear_opt_out=False,
                replace_workflow=False,
            )
