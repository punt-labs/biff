"""Tests for what ``biff enable`` and ``biff disable`` print."""

from __future__ import annotations

from pathlib import Path

import pytest
import typer

from biff.cli.enablement_report import EnablementReport
from biff.commands.hooks_notice import HOOKS_DIR_UNRESOLVED_NOTICE
from biff.wire.git_repo import git_query
from biff.wire.marker_paths import Scope


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    assert git_query(tmp_path, "init", "-q").returncode == 0
    return tmp_path


class TestEnablementReport:
    def test_enable_outside_a_repo_prints_the_notice_and_exits_1(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with pytest.raises(typer.Exit) as raised:
            EnablementReport.enable(
                tmp_path,
                Scope.PROJECT,
                refresh=False,
                clear_opt_out=False,
                replace_workflow=False,
            )
        assert raised.value.exit_code == 1
        assert HOOKS_DIR_UNRESOLVED_NOTICE in capsys.readouterr().out

    def test_enable_then_disable_name_what_changed(
        self, repo: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        EnablementReport.enable(
            repo,
            Scope.PROJECT,
            refresh=False,
            clear_opt_out=False,
            replace_workflow=False,
        )
        enabled = capsys.readouterr().out
        assert ".github/workflows/biff-notify.yml" in enabled
        assert "Git hooks:" in enabled
        EnablementReport.disable(repo, Scope.PROJECT, opt_out=False)
        disabled = capsys.readouterr().out
        assert "CI workflow removed: biff-notify.yml" in disabled
        assert "Git hooks removed:" in disabled

    def test_a_refused_enable_exits_with_the_reason(self, repo: Path) -> None:
        with pytest.raises(SystemExit, match="--scope project"):
            EnablementReport.enable(
                repo,
                Scope.LOCAL,
                refresh=False,
                clear_opt_out=True,
                replace_workflow=False,
            )
