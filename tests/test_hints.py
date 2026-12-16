"""Tests for the hint files that git hooks write and Claude hooks read back."""

from __future__ import annotations

import hashlib
import logging
import subprocess
from contextlib import AbstractContextManager
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from biff.plugins.claude_code.hints import (
    check_plan_hint,
    check_wall_hint,
    expand_branch_plan,
    git_branch,
    handle_post_checkout,
    handle_post_commit,
    handle_pre_push,
)

if TYPE_CHECKING:
    import pytest

# Deterministic worktree root for hint file tests.
_FAKE_WORKTREE = "/test/worktree"
_FAKE_HINT_HASH = hashlib.sha256(_FAKE_WORKTREE.encode()).hexdigest()[:16]


def _hint_mocks(
    tmp_path: Path,
) -> tuple[AbstractContextManager[object], AbstractContextManager[object]]:
    """Context manager stack mocking Path.home and repo-common-root."""
    return (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch(
            "biff.plugins.claude_code.hints.repo_common_root",
            return_value=_FAKE_WORKTREE,
        ),
    )


def _identity(s: str) -> str:
    return s


def _hint_path(tmp_path: Path, name: str) -> Path:
    """Expected hint file path for tests."""
    return tmp_path / ".punt-labs" / "biff" / "hints" / _FAKE_HINT_HASH / name


# ── expand_branch_plan ─────────────────────────────────────────────


class TestExpandBranchPlan:
    """Branch name to plan string conversion."""

    def test_plain_branch(self) -> None:
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            assert expand_branch_plan("feature/auth") == "→ feature/auth"

    def test_bead_id_in_branch(self) -> None:
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            return_value="biff-ka4: post-checkout hook",
        ):
            result = expand_branch_plan("jmf/biff-ka4")
        assert result == "→ biff-ka4: post-checkout hook"

    def test_bead_id_at_start(self) -> None:
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            return_value="biff-ka4: hook",
        ):
            result = expand_branch_plan("biff-ka4-description")
        assert result == "→ biff-ka4: hook"

    def test_no_bead_id(self) -> None:
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            assert expand_branch_plan("main") == "→ main"

    def test_expansion_failure_uses_raw_branch(self) -> None:
        """If expand_bead_id returns the ID unchanged, use the full branch."""
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            result = expand_branch_plan("jmf/biff-xyz")
        assert result == "→ biff-xyz"

    def test_no_false_positive_on_common_branch(self) -> None:
        """Branch names like my-feature must not be truncated to my-feat."""
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            result = expand_branch_plan("my-feature")
        assert result == "→ my-feature"

    def test_no_false_positive_fix_tests(self) -> None:
        """fix-tests must not match as a bead ID."""
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            result = expand_branch_plan("fix-tests")
        assert result == "→ fix-tests"

    def test_no_false_positive_add_logging(self) -> None:
        with patch(
            "biff.client.plan_marker.expand_bead_id",
            side_effect=_identity,
        ):
            result = expand_branch_plan("add-logging")
        assert result == "→ add-logging"


# ── handle_post_checkout ───────────────────────────────────────────


class TestHandlePostCheckout:
    """Git post-checkout handler — plan hint file writing."""

    def test_branch_checkout_writes_hint(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch(
                "biff.plugins.claude_code.hints.git_branch",
                return_value="feature/auth",
            ),
            home_mock,
            wt_mock,
        ):
            result = handle_post_checkout("1")

        assert result is not None
        assert "→ feature/auth" in result
        hint = _hint_path(tmp_path, "plan-hint").read_text().strip()
        assert "→ feature/auth" in hint

    def test_file_checkout_ignored(self) -> None:
        assert handle_post_checkout("0") is None

    def test_empty_branch_flag_ignored(self) -> None:
        assert handle_post_checkout("") is None

    def test_bead_branch_expanded(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch(
                "biff.plugins.claude_code.hints.git_branch",
                return_value="jmf/biff-ka4",
            ),
            patch(
                "biff.client.plan_marker.expand_bead_id",
                return_value="biff-ka4: post-checkout hook",
            ),
            home_mock,
            wt_mock,
        ):
            result = handle_post_checkout("1")

        assert result is not None
        assert "biff-ka4: post-checkout hook" in result

    def test_main_branch_writes_empty_hint(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch("biff.plugins.claude_code.hints.git_branch", return_value="main"),
            home_mock,
            wt_mock,
        ):
            result = handle_post_checkout("1")

        assert result is None  # Empty hint returns None
        hint = _hint_path(tmp_path, "plan-hint").read_text().strip()
        assert hint == ""

    def test_master_branch_writes_empty_hint(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch("biff.plugins.claude_code.hints.git_branch", return_value="master"),
            home_mock,
            wt_mock,
        ):
            result = handle_post_checkout("1")

        assert result is None

    def test_no_branch_returns_none(self) -> None:
        with patch("biff.plugins.claude_code.hints.git_branch", return_value=""):
            assert handle_post_checkout("1") is None


# ── check_plan_hint ────────────────────────────────────────────────


class TestCheckPlanHint:
    """Plan hint file reading and cleanup."""

    def test_reads_and_deletes_hint(self, tmp_path: Path) -> None:
        hp = _hint_path(tmp_path, "plan-hint")
        hp.parent.mkdir(parents=True)
        hp.write_text("→ feature/auth\n")

        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = check_plan_hint()

        assert result is not None
        assert "→ feature/auth" in result
        assert 'source="auto"' in result
        assert not hp.exists()

    def test_empty_hint_clears_plan(self, tmp_path: Path) -> None:
        hp = _hint_path(tmp_path, "plan-hint")
        hp.parent.mkdir(parents=True)
        hp.write_text("\n")

        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = check_plan_hint()

        assert result is not None
        assert "default branch" in result
        assert 'message=""' in result

    def test_no_hint_returns_none(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            assert check_plan_hint() is None

    def test_bead_expanded_hint(self, tmp_path: Path) -> None:
        hp = _hint_path(tmp_path, "plan-hint")
        hp.parent.mkdir(parents=True)
        hp.write_text("→ biff-ka4: post-checkout hook\n")

        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = check_plan_hint()

        assert result is not None
        assert "biff-ka4: post-checkout hook" in result

    def test_quotes_in_content_escaped(self, tmp_path: Path) -> None:
        hp = _hint_path(tmp_path, "plan-hint")
        hp.parent.mkdir(parents=True)
        hp.write_text('→ feature/"quoted"\n')

        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = check_plan_hint()

        assert result is not None
        # Escaped quotes don't break the message="..." syntax
        assert r"feature/\"quoted\"" in result
        assert 'source="auto"' in result


# ── handle_post_commit ─────────────────────────────────────────────


class TestHandlePostCommit:
    """Git post-commit handler — plan hint with commit subject."""

    def test_writes_hint_with_checkmark(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch(
                "biff.plugins.claude_code.hints._get_commit_subject",
                return_value="feat: auto-assign TTY",
            ),
            home_mock,
            wt_mock,
        ):
            result = handle_post_commit()

        assert result == "✓ feat: auto-assign TTY"
        hint = _hint_path(tmp_path, "plan-hint").read_text().strip()
        assert hint == "✓ feat: auto-assign TTY"

    def test_empty_subject_returns_none(self) -> None:
        with patch(
            "biff.plugins.claude_code.hints._get_commit_subject", return_value=""
        ):
            assert handle_post_commit() is None

    def test_hint_picked_up_by_check(self, tmp_path: Path) -> None:
        """End-to-end: post-commit writes hint, check_plan_hint reads it."""
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch(
                "biff.plugins.claude_code.hints._get_commit_subject",
                return_value="fix: status bar height",
            ),
            home_mock,
            wt_mock,
        ):
            handle_post_commit()

        home_mock2, wt_mock2 = _hint_mocks(tmp_path)
        with home_mock2, wt_mock2:
            result = check_plan_hint()

        assert result is not None
        assert "✓ fix: status bar height" in result
        assert 'source="auto"' in result


# ── handle_pre_push ────────────────────────────────────────────────


class TestHandlePrePush:
    """Git pre-push handler — wall hint for default branch pushes."""

    def test_main_branch_writes_hint(self, tmp_path: Path) -> None:
        lines = ["abc123 def456 refs/heads/main 000000"]
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = handle_pre_push(lines)

        assert result is not None
        assert "default branch" in result
        assert _hint_path(tmp_path, "wall-hint").exists()

    def test_master_branch_writes_hint(self, tmp_path: Path) -> None:
        lines = ["abc123 def456 refs/heads/master 000000"]
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = handle_pre_push(lines)

        assert result is not None

    def test_feature_branch_ignored(self) -> None:
        lines = ["abc123 def456 refs/heads/feature/auth 000000"]
        assert handle_pre_push(lines) is None

    def test_empty_refs_ignored(self) -> None:
        assert handle_pre_push([]) is None

    def test_multiple_refs_detects_main(self, tmp_path: Path) -> None:
        lines = [
            "abc123 def456 refs/heads/feature/auth 000000",
            "abc123 def456 refs/heads/main 000000",
        ]
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = handle_pre_push(lines)

        assert result is not None


# ── check_wall_hint ────────────────────────────────────────────────


class TestCheckWallHint:
    """Wall hint file reading and cleanup."""

    def test_reads_and_deletes_hint(self, tmp_path: Path) -> None:
        hp = _hint_path(tmp_path, "wall-hint")
        hp.parent.mkdir(parents=True)
        hp.write_text("Pushed to default branch\n")

        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            result = check_wall_hint()

        assert result is not None
        assert "/wall" in result
        assert '" 10m' in result
        assert not hp.exists()

    def test_no_hint_returns_none(self, tmp_path: Path) -> None:
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            assert check_wall_hint() is None

    def test_end_to_end(self, tmp_path: Path) -> None:
        """Pre-push writes hint, check_wall_hint reads it."""
        lines = ["abc123 def456 refs/heads/main 000000"]
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with home_mock, wt_mock:
            handle_pre_push(lines)

        home_mock2, wt_mock2 = _hint_mocks(tmp_path)
        with home_mock2, wt_mock2:
            result = check_wall_hint()

        assert result is not None
        assert "/wall" in result


# ── Worktree isolation ────────────────────────────────────────────


class TestWorktreeIsolation:
    """Hint files are scoped by worktree — no cross-session races."""

    def test_different_worktrees_isolated(self, tmp_path: Path) -> None:
        """Hint written in worktree A is invisible from worktree B."""
        wt_a = "/repo/worktree-a"
        wt_b = "/repo/worktree-b"
        hash_a = hashlib.sha256(wt_a.encode()).hexdigest()[:16]

        # Write hint in worktree A
        hp = tmp_path / ".punt-labs" / "biff" / "hints" / hash_a / "plan-hint"
        hp.parent.mkdir(parents=True)
        hp.write_text("→ feature/auth\n")

        # Read from worktree B — should see nothing
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("biff.plugins.claude_code.hints.repo_common_root", return_value=wt_b),
        ):
            result = check_plan_hint()

        assert result is None
        assert hp.exists()  # Not consumed by B

    def test_same_worktree_shares_hints(self, tmp_path: Path) -> None:
        """Two sessions in the same worktree share hints (by design)."""
        home_mock, wt_mock = _hint_mocks(tmp_path)
        with (
            patch(
                "biff.plugins.claude_code.hints.git_branch",
                return_value="feature/auth",
            ),
            home_mock,
            wt_mock,
        ):
            handle_post_checkout("1")

        home_mock2, wt_mock2 = _hint_mocks(tmp_path)
        with home_mock2, wt_mock2:
            result = check_plan_hint()

        assert result is not None
        assert "feature/auth" in result


class TestGitFailureIsLogged:
    """A git hook failure gives an empty answer and a warning that says why."""

    def test_missing_git_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        with (
            caplog.at_level(logging.WARNING, logger="biff.plugins.claude_code.hints"),
            patch("subprocess.run", side_effect=FileNotFoundError("git")),
        ):
            assert git_branch() == ""
        assert "git branch could not run: FileNotFoundError" in caplog.text

    def test_nonzero_exit_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:
        failed = subprocess.CompletedProcess(["git"], 128, stdout="", stderr="")
        with (
            caplog.at_level(logging.WARNING, logger="biff.plugins.claude_code.hints"),
            patch("subprocess.run", return_value=failed),
        ):
            assert git_branch() == ""
        assert "git branch exited 128" in caplog.text

    def test_unremovable_wall_hint_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        m_home, m_wt = _hint_mocks(tmp_path)
        hint = _hint_path(tmp_path, "wall-hint")
        hint.parent.mkdir(parents=True)
        hint.write_text("Pushed to default branch\n")
        with (
            m_home,
            m_wt,
            caplog.at_level(logging.WARNING, logger="biff.plugins.claude_code.hints"),
            patch("pathlib.Path.unlink", side_effect=PermissionError("denied")),
        ):
            assert check_wall_hint() is None
        assert "could not be removed: PermissionError" in caplog.text
