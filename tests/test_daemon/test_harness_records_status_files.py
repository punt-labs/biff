"""The disk records remove the status files a session's hook left."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.stores.harness_records import HarnessRecords
from biff.wire.unread import SessionUnread

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_removing_status_files_deletes_every_file_of_that_session_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    unread = tmp_path / ".punt-labs" / "biff" / "unread"
    unread.mkdir(parents=True)
    ours = [unread / f"s-1{suffix}" for suffix in SessionUnread.FILE_SUFFIXES]
    other = unread / f"s-2{SessionUnread.FILE_SUFFIXES[0]}"
    for path in (*ours, other):
        path.write_text("x")

    HarnessRecords(tmp_path / "records").remove_status_files("s-1")

    assert [p.exists() for p in ours] == [False] * len(ours)
    assert other.exists()


def test_the_activity_stamp_reads_the_time_the_hook_last_touched_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    records = HarnessRecords(tmp_path / "records")
    assert records.activity_stamp("s-3").touched_at() is None

    unread = tmp_path / ".punt-labs" / "biff" / "unread"
    unread.mkdir(parents=True)
    (unread / "s-3.active").write_text("")

    assert records.activity_stamp("s-3").touched_at() is not None
