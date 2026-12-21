"""Tests for ``biff.wire.git_root.find_git_root``."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from biff.wire.git_root import find_git_root

if TYPE_CHECKING:
    import pytest


class TestFindGitRoot:
    def test_finds_root(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        assert find_git_root(tmp_path) == tmp_path

    def test_finds_root_from_nested_dir(self, tmp_path: Path) -> None:
        (tmp_path / ".git").mkdir()
        nested = tmp_path / "a" / "b" / "c"
        nested.mkdir(parents=True)
        assert find_git_root(nested) == tmp_path

    def test_returns_none_when_no_git(self, tmp_path: Path) -> None:
        # Patch exists() so the parent walk never finds a .git directory.
        # Without this, TMPDIR inside a git repo (e.g. .tmp/) causes the
        # walk to find the host repo's .git.
        orig_exists = Path.exists

        def _no_git_exists(self: Path) -> bool:
            if self.name == ".git":
                return False
            return orig_exists(self)

        with patch.object(Path, "exists", _no_git_exists):
            assert find_git_root(tmp_path) is None

    def test_a_linked_worktree_file_marks_a_root_too(self, tmp_path: Path) -> None:
        (tmp_path / ".git").write_text("gitdir: elsewhere\n")
        assert find_git_root(tmp_path) == tmp_path

    def test_ceiling_stops_the_walk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".git").mkdir()
        nested = tmp_path / "a" / "b"
        nested.mkdir(parents=True)
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
        assert find_git_root(nested) is None

    def test_ceiling_at_start_is_ignored(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        (tmp_path / ".git").mkdir()
        monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
        assert find_git_root(tmp_path) == tmp_path
