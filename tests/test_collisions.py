"""Tests for detecting concurrent sessions in the same repo."""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Generator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from biff.plugins.claude_code.collisions import detect_collisions
from biff.plugins.claude_code.hook import handle_session_start

if TYPE_CHECKING:
    import pytest

_FAKE_WORKTREE = "/test/worktree"


# ── detect_collisions ─────────────────────────────────────────────


@contextmanager
def _worktree_is(worktree: str) -> Generator[None]:
    """Make collision detection and session start agree on the worktree root."""
    with (
        patch(
            "biff.plugins.claude_code.collisions.repo_common_root",
            return_value=worktree,
        ),
        patch(
            "biff.plugins.claude_code.hook.repo_common_root",
            return_value=worktree,
        ),
    ):
        yield


def _collision_mocks(
    tmp_path: Path,
    *,
    worktree: str = _FAKE_WORKTREE,
    repo_root: Path | None = None,
    repo_slug: str | None = None,
) -> tuple[
    AbstractContextManager[object],
    AbstractContextManager[object],
    AbstractContextManager[object],
    AbstractContextManager[object],
]:
    """Build mock context managers for collision detection tests."""
    fake_root = repo_root or tmp_path / "my-repo"
    return (
        patch("pathlib.Path.home", return_value=tmp_path),
        _worktree_is(worktree),
        patch("biff.wire.git_root.find_git_root", return_value=fake_root),
        patch("biff.wire.git_repo.get_repo_slug", return_value=repo_slug),
    )


class TestDetectCollisions:
    """Collision detection for concurrent sessions in the same worktree."""

    def test_no_active_dir(self, tmp_path: Path) -> None:
        """No ~/.punt-labs/biff/active/ directory → empty list."""
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            assert detect_collisions() == []

    def test_empty_active_dir(self, tmp_path: Path) -> None:
        """Empty active directory → empty list."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            assert detect_collisions() == []

    def test_different_repo_ignored(self, tmp_path: Path) -> None:
        """Active session in a different repo → not a collision."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text(f"kai:abc\nother-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            assert detect_collisions() == []

    def test_different_worktree_ignored(self, tmp_path: Path) -> None:
        """Same repo but different worktree → not a collision."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text("kai:abc\nmy-repo\n/other/worktree\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            assert detect_collisions() == []

    def test_same_repo_same_worktree_detected(self, tmp_path: Path) -> None:
        """Same repo AND same worktree → collision."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text(f"kai:abc\nmy-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            result = detect_collisions()
        assert result == ["kai:abc"]

    def test_fifo_in_active_dir_is_skipped_not_read(self, tmp_path: Path) -> None:
        """A named pipe is not a session file; reading it would block forever."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        os.mkfifo(active_dir / "stray-pipe")
        (active_dir / "kai-abc").write_text(f"kai:abc\nmy-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        results: list[list[str]] = []
        with m_home, m_wt, m_git, m_slug:
            worker = threading.Thread(
                target=lambda: results.append(detect_collisions()), daemon=True
            )
            worker.start()
            worker.join(timeout=5)
        assert results == [["kai:abc"]]

    def test_non_utf8_file_is_skipped(self, tmp_path: Path) -> None:
        """A session file that is not UTF-8 is unreadable, not a crash."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "junk").write_bytes(b"\xff\xfe\n\xff\n")
        (active_dir / "kai-abc").write_text(f"kai:abc\nmy-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            assert detect_collisions() == ["kai:abc"]

    def test_old_format_no_worktree_conservative(self, tmp_path: Path) -> None:
        """Old 2-line format (no worktree) → treated as collision."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text("kai:abc\nmy-repo\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            result = detect_collisions()
        assert result == ["kai:abc"]

    def test_multiple_collisions(self, tmp_path: Path) -> None:
        """Multiple sessions in same repo+worktree → all returned."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text(f"kai:abc\nmy-repo\n{_FAKE_WORKTREE}\n")
        (active_dir / "eric-def").write_text(f"eric:def\nmy-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with m_home, m_wt, m_git, m_slug:
            result = detect_collisions()
        assert sorted(result) == ["eric:def", "kai:abc"]

    def test_no_git_root(self, tmp_path: Path) -> None:
        """No git root → empty list."""
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("biff.wire.git_root.find_git_root", return_value=None),
        ):
            assert detect_collisions() == []

    def test_session_start_includes_advisory(self, tmp_path: Path) -> None:
        """Collision advisory includes coordination guidance."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_text(f"kai:abc\nmy-repo\n{_FAKE_WORKTREE}\n")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with (
            patch("biff.plugins.claude_code.hook.git_branch", return_value="main"),
            m_home,
            m_wt,
            m_git,
            m_slug,
        ):
            result = handle_session_start()
        assert "\u26a0" in result
        assert "kai:abc" in result
        assert "/who" in result
        assert "/plan" in result
        assert "/write" in result
        assert "worktree" in result

    def test_session_start_no_collision_no_advisory(self, tmp_path: Path) -> None:
        """handle_session_start() without collisions has no advisory."""
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with (
            patch("biff.plugins.claude_code.hook.git_branch", return_value="main"),
            m_home,
            m_wt,
            m_git,
            m_slug,
        ):
            result = handle_session_start()
        assert "\u26a0" not in result


class TestUnreadableActiveFilesAreLogged:
    """An active-session file that cannot be read is skipped with a warning."""

    def test_non_utf8_file_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        (active_dir / "kai-abc").write_bytes(b"\xff\xfe\x00")
        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()
        m_home, m_wt, m_git, m_slug = _collision_mocks(tmp_path, repo_root=fake_root)
        with (
            m_home,
            m_wt,
            m_git,
            m_slug,
            caplog.at_level(
                logging.WARNING, logger="biff.plugins.claude_code.collisions"
            ),
        ):
            assert detect_collisions() == []
        assert "is unreadable: UnicodeDecodeError" in caplog.text


class TestPayloadCwdNamesTheRepo:
    """The repo name comes from the payload's cwd, as the worktree root does."""

    def test_find_git_root_starts_at_payload_cwd(self, tmp_path: Path) -> None:
        payload_repo = tmp_path / "payload-repo"
        payload_repo.mkdir()
        m_home, m_wt, _, m_slug = _collision_mocks(tmp_path)
        with (
            m_home,
            m_wt,
            m_slug,
            patch(
                "biff.wire.git_root.find_git_root",
                return_value=tmp_path / "my-repo",
            ) as find_root,
        ):
            detect_collisions({"cwd": str(payload_repo)})
        find_root.assert_called_once_with(payload_repo)
