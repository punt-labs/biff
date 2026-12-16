"""Tests for ActiveMarker: the file that marks a session active."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from biff.claude_code.active_marker import ActiveMarker


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the biff data directory at a temporary home."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def _marker_file(home: Path, name: str) -> Path:
    return home / ".punt-labs" / "biff" / "active" / name


class TestWrite:
    """ActiveMarker.write leaves key, repo and worktree root, one per line."""

    def test_writes_three_lines(self, _home: Path) -> None:
        ActiveMarker("repo", "kai:abc", "/work/repo").write()
        text = _marker_file(_home, "kai-abc").read_text()
        assert text == "kai:abc\nrepo\n/work/repo\n"

    def test_worktree_root_defaults_to_empty(self, _home: Path) -> None:
        ActiveMarker("repo", "kai:abc").write()
        text = _marker_file(_home, "kai-abc").read_text()
        assert text == "kai:abc\nrepo\n\n"

    def test_colon_in_the_key_becomes_a_dash_in_the_file_name(
        self, _home: Path
    ) -> None:
        ActiveMarker("repo", "a:b:c").write()
        assert _marker_file(_home, "a-b-c").is_file()


class TestWriteLogged:
    """ActiveMarker.write_logged reports an OSError in the log, not to the caller."""

    def test_writes_like_write(self, _home: Path) -> None:
        ActiveMarker("repo", "kai:abc", "/w").write_logged()
        assert _marker_file(_home, "kai-abc").is_file()

    def test_logs_instead_of_raising(
        self, _home: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        active = _home / ".punt-labs" / "biff" / "active"
        active.parent.mkdir(parents=True)
        active.write_text("not a directory")
        with caplog.at_level(logging.WARNING, logger="biff.claude_code.active_marker"):
            ActiveMarker("repo", "kai:abc").write_logged()
        assert "Failed to write active marker" in caplog.text

    def test_logged_failure_keeps_the_traceback_that_names_the_path(
        self, _home: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        active = _home / ".punt-labs" / "biff" / "active"
        active.parent.mkdir(parents=True)
        active.write_text("not a directory")
        with caplog.at_level(logging.WARNING, logger="biff.claude_code.active_marker"):
            ActiveMarker("repo", "kai:abc").write_logged()
        assert "Traceback" in caplog.text
        assert str(active) in caplog.text
