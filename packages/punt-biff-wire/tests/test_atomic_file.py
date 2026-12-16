"""Tests for AtomicFile: whole-file writes that readers never see half done."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.wire.atomic_file import AtomicFile


class TestWrite:
    """AtomicFile.write replaces the file's content in one step."""

    def test_creates_the_file_and_missing_parents(self, tmp_path: Path) -> None:
        target = tmp_path / "a" / "b" / "state.json"
        AtomicFile(target).write("one")
        assert target.read_text() == "one"

    def test_replaces_existing_content(self, tmp_path: Path) -> None:
        target = tmp_path / "state.json"
        target.write_text("old")
        AtomicFile(target).write("new")
        assert target.read_text() == "new"

    def test_leaves_no_temporary_file_behind(self, tmp_path: Path) -> None:
        target = tmp_path / "state.json"
        AtomicFile(target).write("x")
        assert [p.name for p in tmp_path.iterdir()] == ["state.json"]

    def test_failed_write_removes_its_temporary_file(self, tmp_path: Path) -> None:
        target = tmp_path / "state.json"
        target.mkdir()
        with pytest.raises(OSError):
            AtomicFile(target).write("x")
        assert [p.name for p in tmp_path.iterdir()] == ["state.json"]


class TestWriteIfChanged:
    """AtomicFile.write_if_changed skips a write that would change nothing."""

    def test_writes_when_the_file_is_absent(self, tmp_path: Path) -> None:
        target = tmp_path / "unread.json"
        AtomicFile(target).write_if_changed("a")
        assert target.read_text() == "a"

    def test_writes_when_the_content_differs(self, tmp_path: Path) -> None:
        target = tmp_path / "unread.json"
        target.write_text("a")
        AtomicFile(target).write_if_changed("b")
        assert target.read_text() == "b"

    def test_keeps_the_file_untouched_when_content_matches(
        self, tmp_path: Path
    ) -> None:
        target = tmp_path / "unread.json"
        target.write_text("a")
        before = target.stat().st_mtime_ns
        AtomicFile(target).write_if_changed("a")
        assert target.stat().st_mtime_ns == before
