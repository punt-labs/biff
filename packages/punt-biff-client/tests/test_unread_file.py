"""The unread status file the status bar reads: one JSON file per session."""

from __future__ import annotations

import json
from pathlib import Path

from biff.client.unread_file import MAX_UNREAD_COUNT, write_unread_file
from biff.client.unread_status import UnreadStatus
from biff.wire.models import UnreadSummary


def _status(count: int) -> UnreadStatus:
    return UnreadStatus(
        UnreadSummary(count=count),
        repo_name="r",
        user="kai",
        tty_name="t",
        biff_enabled=True,
    )


def test_the_file_holds_the_session_the_status_bar_shows(tmp_path: Path) -> None:
    path = tmp_path / "unread.json"
    write_unread_file(path, _status(3))
    data = json.loads(path.read_text())
    assert (data["user"], data["tty_name"], data["count"]) == ("kai", "t", 3)


def test_a_count_over_the_maximum_is_clamped(tmp_path: Path) -> None:
    path = tmp_path / "unread.json"
    write_unread_file(path, _status(MAX_UNREAD_COUNT + 50))
    assert json.loads(path.read_text())["count"] == MAX_UNREAD_COUNT
