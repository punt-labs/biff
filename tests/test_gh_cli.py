"""Tests for the GitHub CLI probe doctor runs."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.commands.gh_cli import GhCli
from tests._fake_gh import fake_gh

if TYPE_CHECKING:
    from pathlib import Path


class TestIsAuthenticated:
    def test_a_zero_exit_is_logged_in(self, tmp_path: Path) -> None:
        assert GhCli(fake_gh(tmp_path, 0)).is_authenticated()

    def test_a_non_zero_exit_is_not_logged_in(self, tmp_path: Path) -> None:
        assert not GhCli(fake_gh(tmp_path, 1)).is_authenticated()

    def test_a_gh_that_stalls_is_not_logged_in(self, tmp_path: Path) -> None:
        gh = tmp_path / "gh"
        gh.write_text("#!/bin/sh\nsleep 30\n")
        gh.chmod(0o755)
        assert not GhCli(str(gh), timeout=0.2).is_authenticated()

    def test_a_missing_executable_raises(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            GhCli(str(tmp_path / "absent")).is_authenticated()
