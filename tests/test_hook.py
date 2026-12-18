"""Tests for biff hook dispatcher (DES-017).

Unit tests for the pure handler functions.  These test business logic
without I/O — no stdin/stdout mocking, no git repo, no config files.
"""

from __future__ import annotations

import io
import json
import logging
import os
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, patch

import psutil
import pytest

from biff.claude_code import _hook_entry
from biff.claude_code.active_marker import ActiveMarker
from biff.claude_code.hook import (
    _open_session,
    _resolve_identity,
    handle_post_bash,
    handle_post_pr,
    handle_pre_compact,
    handle_pre_tool_use,
    handle_session_end,
    handle_session_resume,
    handle_session_start,
    run_pre_tool_use,
    run_session_end,
)
from biff.claude_code.hook_enablement import has_active_session, is_lux_enabled
from biff.claude_code.hook_output import read_hook_input
from biff.claude_code.session_errors import SessionNotEndedError
from biff.client.markers import PlanGate, write_plan_marker, write_wall_marker
from biff.client.session_handle import SessionHandleStore
from biff.wire.models import UserSession
from biff.wire.session_routing import SessionRouting

# Deterministic worktree root for hint file tests.
_FAKE_WORKTREE = "/test/worktree"


def _hint_mocks(tmp_path: Path):
    """Context manager stack mocking Path.home and repo-common-root."""
    return (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch(
            "biff.claude_code.hook.repo_common_root",
            return_value=_FAKE_WORKTREE,
        ),
    )


def _bash_result(stdout: str) -> dict[str, object]:
    """Return a Bash ``tool_response`` in the shape Claude Code sends hooks."""
    return {"stdout": stdout, "stderr": "", "interrupted": False, "isImage": False}


# ── handle_post_bash ─────────────────────────────────────────────────


class TestHandlePostBash:
    """Bead claim detection in PostToolUse Bash handler."""

    def test_bead_claim_equals_format(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd update biff-7vp --status=in_progress"},
            "tool_response": _bash_result("\u2713 Updated issue: biff-7vp"),
        }
        result = handle_post_bash(data)
        assert result is not None
        assert "/plan" in result

    def test_bead_claim_space_format(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd update biff-7vp --status in_progress"},
            "tool_response": _bash_result("\u2713 Updated issue: biff-7vp"),
        }
        result = handle_post_bash(data)
        assert result is not None
        assert "/plan" in result

    def test_chained_command(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {
                "command": "cd /tmp && bd update biff-7vp --status=in_progress"
            },
            "tool_response": _bash_result("\u2713 Updated issue: biff-7vp"),
        }
        assert handle_post_bash(data) is not None

    def test_non_bead_command_ignored(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "ls -la"},
            "tool_response": _bash_result("total 42\n..."),
        }
        assert handle_post_bash(data) is None

    def test_git_command_ignored(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
            "tool_response": _bash_result("On branch main\n..."),
        }
        assert handle_post_bash(data) is None

    def test_bd_list_ignored(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd list --status=open"},
            "tool_response": _bash_result("\u2713 some output"),
        }
        assert handle_post_bash(data) is None

    def test_failed_bead_claim_ignored(self) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd update biff-999 --status=in_progress"},
            "tool_response": _bash_result("Error: issue not found"),
        }
        assert handle_post_bash(data) is None

    def test_empty_input(self) -> None:
        assert handle_post_bash({}) is None

    def test_missing_tool_input(self) -> None:
        data: dict[str, object] = {"tool_name": "Bash"}
        assert handle_post_bash(data) is None

    def test_missing_command(self) -> None:
        data: dict[str, object] = {"tool_input": {}}
        assert handle_post_bash(data) is None

    @pytest.mark.parametrize(
        "response", [{"unexpected": "dict"}, "\u2713 Updated issue: biff-7vp", None]
    )
    def test_claim_result_without_stdout_is_logged(
        self, response: object, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A claim whose result carries no stdout says so, since the hint is lost."""
        caplog.set_level(logging.WARNING, logger="biff.claude_code.hook")
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd update biff-7vp --status=in_progress"},
            "tool_response": response,
        }
        assert handle_post_bash(data) is None
        assert "no stdout" in caplog.text

    def test_other_command_without_stdout_is_silent(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.WARNING, logger="biff.claude_code.hook")
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "git status"},
            "tool_response": "On branch main",
        }
        assert handle_post_bash(data) is None
        assert not caplog.records


# ── handle_post_pr ───────────────────────────────────────────────────


class TestHandlePostPr:
    """PR create/merge detection in PostToolUse GitHub handler."""

    def test_create_pr_without_title_never_parses_the_response(self) -> None:
        """A missing title is rejected before the response is decoded."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {},
            "tool_response": "[" * 200_000,
        }
        assert handle_post_pr(data) is None

    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_create_pr_github_prefix(self, _mock: object) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hook dispatcher"},
            "tool_response": json.dumps({"number": 42}),
        }
        result = handle_post_pr(data)
        assert result is not None
        assert "Created PR #42" in result
        assert "feat: hook dispatcher" in result
        assert "/wall" in result
        assert '" 10m' in result

    @patch("biff.claude_code.hook.is_lux_enabled", return_value=False)
    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_create_pr_plugin_prefix(self, _wall: object, _lux: object) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__plugin_github_github__create_pull_request",
            "tool_input": {"title": "feat: hook dispatcher"},
            "tool_response": json.dumps({"number": 42}),
        }
        result = handle_post_pr(data)
        assert result is not None
        assert "Created PR #42" in result

    @patch("biff.claude_code.hook.is_lux_enabled", return_value=False)
    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_create_pr_response_as_dict(self, _wall: object, _lux: object) -> None:
        """tool_response may arrive as dict instead of JSON string."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hook dispatcher"},
            "tool_response": {"number": 42},
        }
        result = handle_post_pr(data)
        assert result is not None
        assert "Created PR #42" in result

    @patch("biff.claude_code.hook.is_lux_enabled", return_value=False)
    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_merge_pr_with_title(self, _wall: object, _lux: object) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__merge_pull_request",
            "tool_input": {"pullNumber": 42, "commit_title": "feat: hook dispatcher"},
            "tool_response": "{}",
        }
        result = handle_post_pr(data)
        assert result is not None
        assert "Merged PR #42" in result
        assert "feat: hook dispatcher" in result

    @patch("biff.claude_code.hook.is_lux_enabled", return_value=False)
    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_merge_pr_pull_number_field(self, _wall: object, _lux: object) -> None:
        """Both pullNumber and pull_number field names are accepted."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__merge_pull_request",
            "tool_input": {"pull_number": 42},
            "tool_response": "{}",
        }
        result = handle_post_pr(data)
        assert result is not None
        assert "Merged PR #42" in result

    @patch("biff.client.markers.read_wall_marker", return_value=None)
    def test_merge_pr_no_title(self, _mock: object) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__merge_pull_request",
            "tool_input": {"pullNumber": 42},
            "tool_response": "{}",
        }
        result = handle_post_pr(data)
        assert result is not None
        assert '/wall "Merged PR #42"' in result
        # Without a title, the merge message has no ": title" suffix.
        assert "Merged PR #42:" not in result

    def test_create_pr_missing_title(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {},
            "tool_response": json.dumps({"number": 42}),
        }
        assert handle_post_pr(data) is None

    def test_create_pr_missing_number(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hook dispatcher"},
            "tool_response": "{}",
        }
        assert handle_post_pr(data) is None

    def test_merge_pr_missing_number(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__merge_pull_request",
            "tool_input": {},
            "tool_response": "{}",
        }
        assert handle_post_pr(data) is None

    def test_unknown_tool(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__list_issues",
            "tool_input": {},
            "tool_response": "{}",
        }
        assert handle_post_pr(data) is None

    def test_empty_input(self) -> None:
        assert handle_post_pr({}) is None

    def test_missing_tool_input(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
        }
        assert handle_post_pr(data) is None

    def test_empty_title_rejected(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": ""},
            "tool_response": json.dumps({"number": 42}),
        }
        assert handle_post_pr(data) is None

    def test_wall_active_skips_wall_suggestion(self) -> None:
        """When a wall is already active, skip /wall but keep Lux if enabled."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hooks"},
            "tool_response": json.dumps({"number": 99}),
        }
        with (
            patch("biff.client.markers.read_wall_marker", return_value="deploy freeze"),
            patch("biff.claude_code.hook.is_lux_enabled", return_value=False),
        ):
            result = handle_post_pr(data)
        assert result is None

    def test_wall_active_with_lux_shows_dashboard(self) -> None:
        """Wall active + Lux enabled: skip /wall, still show Lux dashboard."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hooks"},
            "tool_response": json.dumps({"number": 99}),
        }
        with (
            patch("biff.client.markers.read_wall_marker", return_value="deploy freeze"),
            patch("biff.claude_code.hook.is_lux_enabled", return_value=True),
        ):
            result = handle_post_pr(data)
        assert result is not None
        assert "/wall" not in result
        assert "/lux:dashboard" in result

    def test_no_wall_includes_wall_suggestion(self) -> None:
        """When no wall is active, suggest /wall with 10m TTL."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hooks"},
            "tool_response": json.dumps({"number": 99}),
        }
        with patch("biff.client.markers.read_wall_marker", return_value=None):
            result = handle_post_pr(data)
        assert result is not None
        assert "/wall" in result
        assert '" 10m' in result


# ── handle_session_start ────────────────────────────────────────────


class TestHandleSessionStart:
    """SessionStart(startup) handler — branch detection and nudges."""

    def test_includes_tty_nudge(self) -> None:
        with patch("biff.claude_code.hook.git_branch", return_value=""):
            result = handle_session_start()
        assert "/tty" in result

    def test_includes_read_nudge(self) -> None:
        with patch("biff.claude_code.hook.git_branch", return_value=""):
            result = handle_session_start()
        assert "/read" in result

    def test_branch_included_in_plan_nudge(self) -> None:
        with patch("biff.claude_code.hook.git_branch", return_value="feature/auth"):
            result = handle_session_start()
        assert "→ feature/auth" in result
        assert 'source="auto"' in result

    def test_bead_branch_expanded(self) -> None:
        with (
            patch(
                "biff.claude_code.hook.git_branch",
                return_value="jmf/biff-ka4",
            ),
            patch(
                "biff.client.plan_marker.expand_bead_id",
                return_value="biff-ka4: post-checkout hook",
            ),
        ):
            result = handle_session_start()
        assert "→ biff-ka4: post-checkout hook" in result

    def test_no_branch_still_returns_context(self) -> None:
        with patch("biff.claude_code.hook.git_branch", return_value=""):
            result = handle_session_start()
        assert "Biff session starting" in result
        assert "/plan" in result

    def test_main_branch_included(self) -> None:
        with patch("biff.claude_code.hook.git_branch", return_value="main"):
            result = handle_session_start()
        assert "→ main" in result

    def test_quotes_in_branch_escaped(self) -> None:
        with patch(
            "biff.claude_code.hook.git_branch",
            return_value='feature/"quotes"',
        ):
            result = handle_session_start()
        assert r"\"quotes\"" in result
        assert 'source="auto"' in result

    def test_active_wall_included(self, tmp_path: Path) -> None:
        """Active (non-expired) wall text appears in startup context."""

        future = datetime.now(UTC) + timedelta(hours=1)
        m_home, m_wt = _hint_mocks(tmp_path)
        with (
            m_home,
            m_wt,
            patch("biff.claude_code.hook.git_branch", return_value="main"),
        ):
            write_wall_marker(_FAKE_WORKTREE, "deploy freeze", future)
            result = handle_session_start()
        assert "Active wall: deploy freeze" in result

    def test_no_wall_no_wall_line(self, tmp_path: Path) -> None:
        """Without a wall marker, no wall text in startup context."""
        m_home, m_wt = _hint_mocks(tmp_path)
        with (
            m_home,
            m_wt,
            patch("biff.claude_code.hook.git_branch", return_value="main"),
        ):
            result = handle_session_start()
        assert "Active wall" not in result


# ── handle_session_resume ───────────────────────────────────────────


class TestHandleSessionResume:
    """SessionStart(resume|compact) handler — re-orientation nudge."""

    def test_includes_read_nudge(self) -> None:
        result = handle_session_resume()
        assert "/read" in result

    def test_mentions_resume(self) -> None:
        result = handle_session_resume()
        assert "resumed" in result


class TestOpenSessionFromHook:
    """SessionStart opens the session through biffd from the payload's session_id."""

    def test_opens_with_the_payload(self) -> None:

        opener = AsyncMock()
        with patch(
            "biff.claude_code.daemon_session.DaemonSessionOpener.for_host",
            return_value=opener,
        ):
            _open_session({"session_id": "sid-1", "source": "resume"})

        opener.open.assert_awaited_once_with(
            {"session_id": "sid-1", "source": "resume"}
        )

    def test_open_failure_is_swallowed(self) -> None:
        """A registration failure must not break session startup."""

        opener = AsyncMock()
        opener.open.side_effect = OSError("biffd unreachable")
        with patch(
            "biff.claude_code.daemon_session.DaemonSessionOpener.for_host",
            return_value=opener,
        ):
            _open_session({"session_id": "sid-1"})  # must not raise

    def test_open_failure_is_logged(self, caplog: pytest.LogCaptureFixture) -> None:

        opener = AsyncMock()
        opener.open.side_effect = OSError("biffd unreachable")
        with patch(
            "biff.claude_code.daemon_session.DaemonSessionOpener.for_host",
            return_value=opener,
        ):
            _open_session({"session_id": "sid-1"})

        assert "biffd unreachable" in caplog.text


class TestResolveIdentity:
    """_resolve_identity prefers agent_id over session_id (design §3b)."""

    def test_agent_id_preferred_over_session_id(self) -> None:

        result = _resolve_identity({"agent_id": "agent-1", "session_id": "leader-sid"})
        assert result == "agent-1"

    def test_falls_back_to_session_id(self) -> None:

        assert _resolve_identity({"session_id": "leader-sid"}) == "leader-sid"

    def test_neither_present_returns_none(self) -> None:

        assert _resolve_identity({}) is None

    def test_empty_agent_id_falls_back(self) -> None:

        result = _resolve_identity({"agent_id": "", "session_id": "leader-sid"})
        assert result == "leader-sid"


# ── handle_pre_compact ─────────────────────────────────────────────


class TestHandlePreCompact:
    """PreCompact handler — plan injection before context compaction."""

    def test_with_plan_marker(self, tmp_path: Path) -> None:
        """When plan marker exists, plan text is injected."""

        m_home, m_wt = _hint_mocks(tmp_path)
        with m_home, m_wt:
            write_plan_marker(_FAKE_WORKTREE, "sid-1", "biff-sgl: PreCompact hook")
            result = handle_pre_compact({"session_id": "sid-1"})
        assert "Current biff plan: biff-sgl: PreCompact hook" in result
        assert "/read" in result

    def test_without_plan_marker(self) -> None:
        """When no plan marker, returns generic compaction message."""
        with patch("biff.claude_code.hook.repo_common_root", return_value=""):
            result = handle_pre_compact({"session_id": "sid-1"})
        assert "resumed after compaction" in result
        assert "/read" in result

    def test_no_data_returns_generic_message(self) -> None:
        """Called with no payload at all (defensive default) still works."""
        with patch("biff.claude_code.hook.repo_common_root", return_value=""):
            result = handle_pre_compact()
        assert "resumed after compaction" in result

    def test_different_identity_sees_no_plan(self, tmp_path: Path) -> None:
        """PreCompact reads only the CALLING session's own plan marker."""

        m_home, m_wt = _hint_mocks(tmp_path)
        with m_home, m_wt:
            write_plan_marker(_FAKE_WORKTREE, "sid-1", "sid-1's plan")
            result = handle_pre_compact({"session_id": "sid-2"})
        assert "resumed after compaction" in result

    def test_no_git_root(self) -> None:
        """When not in a git repo, returns generic compaction message."""
        with (
            patch("biff.wire.git_root.find_git_root", return_value=None),
            patch("biff.client.markers.read_plan_marker", return_value=None),
        ):
            result = handle_pre_compact()
        assert "resumed after compaction" in result


# ── handle_session_end ──────────────────────────────────────────────


def _open_session_files(home: Path, session_id: str, repo: str) -> str:
    """Leave the files an opened session has: marker, handle, unread status."""

    routing = SessionRouting(session_id)
    key = routing.session_key("kai")
    ActiveMarker(repo, key, str(home / repo)).write()
    data_root = home / ".punt-labs" / "biff"
    handle = SessionHandleStore(data_root / "sessions").write(routing, key)
    os.utime(handle, (1, 1))  # left by a run that began before this hook did
    unread = routing.unread_path(data_root / "unread")
    unread.parent.mkdir(parents=True, exist_ok=True)
    unread.write_text("{}")
    return key


class TestHandleSessionEnd:
    """SessionEnd handler — biffd ends the session; without it the files go."""

    @pytest.fixture(autouse=True)
    def _home(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))

    def test_unreachable_biffd_removes_the_sessions_files(self, tmp_path: Path) -> None:
        key = _open_session_files(tmp_path, "sid-1", "my-repo")

        count = handle_session_end({"session_id": "sid-1"})

        biff = tmp_path / ".punt-labs" / "biff"
        assert count == 0
        assert not (biff / "active" / key.replace(":", "-")).exists()
        assert not (biff / "sessions" / "sid-1").exists()
        assert not (biff / "unread" / "sid-1.json").exists()

    def test_unreachable_biffd_leaves_no_sentinel(self, tmp_path: Path) -> None:
        _open_session_files(tmp_path, "sid-1", "my-repo")

        handle_session_end({"session_id": "sid-1"})

        assert not (tmp_path / ".punt-labs" / "biff" / "sentinels").exists()

    def test_a_sibling_session_keeps_its_files(self, tmp_path: Path) -> None:
        _open_session_files(tmp_path, "sid-1", "my-repo")
        sibling = _open_session_files(tmp_path, "sid-2", "my-repo")

        handle_session_end({"session_id": "sid-1"})

        active = tmp_path / ".punt-labs" / "biff" / "active"
        assert [p.name for p in active.iterdir()] == [sibling.replace(":", "-")]

    def test_the_ending_session_takes_its_plan_marker_with_it(
        self, tmp_path: Path
    ) -> None:

        plans = tmp_path / ".punt-labs" / "biff" / "plans"
        write_plan_marker("/repo", "sid-1", "mine")
        write_plan_marker("/repo", "sid-2", "sibling's")

        class Ended:
            def end(self) -> int:
                return 1

        with patch("biff.claude_code.hook._lifecycle", return_value=Ended()):
            handle_session_end({"session_id": "sid-1"})

        assert [p.name for p in plans.iterdir()] == ["sid-2"]

    @pytest.mark.usefixtures("tmp_path")
    def test_an_end_biffd_refuses_keeps_the_plan_marker(self) -> None:

        write_plan_marker("/repo", "sid-1", "mine")

        class Refusing:
            def end(self) -> int:
                raise SessionNotEndedError("biffd refused")

        with (
            patch("biff.claude_code.hook._lifecycle", return_value=Refusing()),
            pytest.raises(SessionNotEndedError),
        ):
            handle_session_end({"session_id": "sid-1"})

        assert PlanGate.has("/repo", "sid-1")

    def test_a_payload_without_a_session_changes_nothing(self, tmp_path: Path) -> None:
        key = _open_session_files(tmp_path, "sid-1", "my-repo")

        count = handle_session_end({})

        active = tmp_path / ".punt-labs" / "biff" / "active"
        assert (count, [p.name for p in active.iterdir()]) == (
            0,
            [key.replace(":", "-")],
        )


# ── handle_pre_tool_use ──────────────────────────────────────────────


def _gate_mocks(*, plan: bool):
    """Return patches for the PreToolUse plan gate.

    Patches ``has_active_session`` to ``True`` so the gate logic is
    exercised (the liveness check is tested separately).
    """
    return (
        patch("biff.claude_code.hook.has_active_session", return_value=True),
        patch(
            "biff.claude_code.hook.repo_common_root",
            return_value=_FAKE_WORKTREE,
        ),
        patch("biff.client.markers.PlanGate.has", return_value=plan),
    )


def _deny_reason(result: dict[str, object]) -> str:
    """Extract the deny reason from a PreToolUse hard-gate response.

    The gate is a hard deny (DES-051): ``permissionDecision`` must be
    ``"deny"`` and the actionable instructions travel in
    ``permissionDecisionReason`` (DES-026), never a non-blocking
    ``additionalContext`` nudge.
    """
    output = cast("dict[str, object]", result["hookSpecificOutput"])
    assert output["hookEventName"] == "PreToolUse"
    assert output["permissionDecision"] == "deny", (
        "PreToolUse gate must hard-deny, not nudge via additionalContext"
    )
    assert "additionalContext" not in output, (
        "deny response carries its reason in permissionDecisionReason"
    )
    return str(output["permissionDecisionReason"])


class TestHasActiveSession:
    """Liveness check: has_active_session() and PreToolUse early return."""

    def test_no_active_dir(self, tmp_path: Path) -> None:
        """Missing active directory returns False."""
        with patch("biff.wire._stdlib.biff_data_dir", return_value=tmp_path):
            assert has_active_session() is False

    def test_empty_active_dir(self, tmp_path: Path) -> None:
        """Empty active directory returns False."""
        (tmp_path / "active").mkdir()
        with patch("biff.wire._stdlib.biff_data_dir", return_value=tmp_path):
            assert has_active_session() is False

    def test_active_session_file_returns_true(self, tmp_path: Path) -> None:
        """Active directory with a session file returns True."""
        active = tmp_path / "active"
        active.mkdir()
        (active / "kai-abc12345").write_text("kai:abc12345\nmy-repo\n")
        with patch("biff.wire._stdlib.biff_data_dir", return_value=tmp_path):
            assert has_active_session() is True

    def test_pre_tool_use_returns_none_without_active_session(self) -> None:
        """handle_pre_tool_use returns None when no MCP server is running."""
        with patch("biff.claude_code.hook.has_active_session", return_value=False):
            result = handle_pre_tool_use({})
        assert result is None

    def test_pre_tool_use_still_gates_with_active_session(self) -> None:
        """handle_pre_tool_use hard-denies when server IS running and plan not set."""
        m_active, m_wt, m_plan = _gate_mocks(plan=False)
        with m_active, m_wt, m_plan:
            result = handle_pre_tool_use({})
        assert result is not None
        reason = _deny_reason(result)
        assert "/plan" in reason


class TestHandlePreToolUse:
    """PreToolUse gate: hard-deny Edit/Write without a set plan.

    Conforms to the ``claude-code-biff.tex`` Z model: ``PreToolHookAllow``
    is enabled for edit tools only when ``planSet = ztrue``; otherwise
    only ``PreToolHookDeny`` (``pdDeny``) is reachable.  The gate depends
    on the plan marker alone — never on beads or ``bd`` (DES-051).
    """

    def test_plan_missing_denies_with_plan_instruction(self) -> None:
        m_active, m_wt, m_plan = _gate_mocks(plan=False)
        with m_active, m_wt, m_plan:
            result = handle_pre_tool_use({})
        assert result is not None
        reason = _deny_reason(result)
        assert "/plan" in reason
        assert "bd" not in reason

    def test_plan_present_allows(self) -> None:
        m_active, m_wt, m_plan = _gate_mocks(plan=True)
        with m_active, m_wt, m_plan:
            result = handle_pre_tool_use({})
        assert result is None

    def test_gate_never_invokes_bd(self) -> None:
        """The gate must never shell out to ``bd`` to re-validate the marker.

        The gate trusts the marker as ground truth; a hard-blocking gate
        that re-validated via subprocess on every edit would hang tool
        calls on ``bd``'s latency and availability.
        """
        m_active, m_wt, m_plan = _gate_mocks(plan=False)
        with (
            m_active,
            m_wt,
            m_plan,
            patch("subprocess.run") as mock_run,
        ):
            handle_pre_tool_use({})
        mock_run.assert_not_called()

    def test_other_identity_plan_does_not_satisfy_own_gate(self) -> None:
        """The gate denies when only a SIBLING identity has a plan set.

        The om9 fix's central invariant: PreToolHookAllow's guard --
        ``identity? IN dom planSet AND planSet(identity?) = ztrue`` -- is
        keyed on THAT SPECIFIC identity, not any identity's plan marker
        present in the same worktree.  The DES-054 two-key fallback
        (``agent_id`` -> ``session_id`` -> ``None``) is *this caller's
        own* identity ladder, never a sibling's: a sibling ``agent-sibling``
        having a plan must not satisfy ``agent-me``'s gate when neither
        ``agent-me`` (agent_id) nor its leader (session_id) nor the shared
        bucket has a plan of its own (the shared bucket is not consulted).
        """
        my_agent = "agent-me"
        my_session = "leader-sid"
        other_identity = "agent-sibling"

        def _plan_by_identity(_root: str, identity: str | None) -> bool:
            return identity == other_identity

        with (
            patch("biff.claude_code.hook.has_active_session", return_value=True),
            patch(
                "biff.claude_code.hook.repo_common_root",
                return_value=_FAKE_WORKTREE,
            ),
            patch(
                "biff.client.markers.PlanGate.has", side_effect=_plan_by_identity
            ) as mock_has,
        ):
            result = handle_pre_tool_use(
                {"agent_id": my_agent, "session_id": my_session}
            )
        assert result is not None, "sibling's plan must not satisfy my gate"
        reason = _deny_reason(result)
        assert "/plan" in reason
        # The gate consulted MY own identities (agent -> session), in
        # preference order — never the sibling's key, and never the shared
        # bucket, which an identified caller does not read.
        # (The trailing shared-bucket read is the diagnostic probe, which logs
        # and never authorizes; the first two calls are the gate's ladder.)
        identities_queried = [call.args[1] for call in mock_has.call_args_list]
        assert identities_queried[:2] == [my_agent, my_session]
        assert identities_queried[2:] in ([], [None])
        assert other_identity not in identities_queried

    def test_session_id_fallback_allows_when_agent_id_has_no_marker(self) -> None:
        """A dispatched subagent's own edits unblock via the session_id fallback.

        The DES-054 RISK-2 closure: a subagent's ``Bash``-invoked ``biff
        plan`` can only see the shared ``claude`` PID and therefore only
        writes under the leader's ``session_id`` (no channel today for a
        subagent's ``Bash`` tool to learn its own ``agent_id``). Without
        the fallback, the subagent's own ``PreToolUse`` (whose payload
        carries the subagent's ``agent_id``) would find no marker under
        ``agent_id`` and permanently deny every edit. The read path
        walking ``agent_id`` -> ``session_id`` finds the leader-written
        marker and allows.
        """
        my_agent = "agent-me"
        my_session = "leader-sid"

        def _plan_by_identity(_root: str, identity: str | None) -> bool:
            # Only the session_id (leader's) has a marker; my agent_id does not.
            return identity == my_session

        with (
            patch("biff.claude_code.hook.has_active_session", return_value=True),
            patch(
                "biff.claude_code.hook.repo_common_root",
                return_value=_FAKE_WORKTREE,
            ),
            patch("biff.client.markers.PlanGate.has", side_effect=_plan_by_identity),
        ):
            result = handle_pre_tool_use(
                {"agent_id": my_agent, "session_id": my_session}
            )
        assert result is None, (
            "the session_id fallback must satisfy the gate — DES-054 RISK-2"
        )


class TestPreToolUseFailsClosed:
    """The gate entrypoint denies when it cannot evaluate its condition.

    A hard control that silently grants access on an unexpected error is
    the same bug as no control at all (DES-051). If reading the plan
    marker raises, ``run_pre_tool_use`` must emit a deny, not let the edit
    through.
    """

    def test_marker_read_error_emits_deny(self) -> None:
        emitted: list[dict[str, object]] = []
        with (
            patch("biff.claude_code.hook.biff_enablement", return_value=True),
            patch("biff.claude_code.hook.read_hook_input", return_value={}),
            patch("biff.claude_code.hook.has_active_session", return_value=True),
            patch(
                "biff.claude_code.hook.repo_common_root",
                return_value=_FAKE_WORKTREE,
            ),
            patch("biff.client.markers.PlanGate.has", side_effect=OSError("boom")),
            patch("biff.claude_code.hook.emit", side_effect=emitted.append),
        ):
            run_pre_tool_use()
        assert len(emitted) == 1
        reason = _deny_reason(emitted[0])
        assert "/plan" in reason
        assert "bd" not in reason


# ── Z spec invariant coverage ─────────────────────────────────────────


class TestZSpecPlanConsistency:
    """Z spec §4 invariant 14: planSet=zfalse => planSource=empty.

    In the implementation, UserSession always has plan_source="manual"
    as a default. The Z spec invariant maps to: when plan is empty,
    the plan_source value is irrelevant (default state). We verify
    the session model's default state satisfies this.
    """

    def test_new_session_has_empty_plan(self) -> None:
        """A fresh UserSession has plan="" (planSet = zfalse)."""

        session = UserSession(user="kai")
        assert session.plan == ""

    def test_plan_set_has_source(self) -> None:
        """When plan is set, plan_source must be present (invariant 15)."""

        session = UserSession(user="kai", plan="working on hooks")
        assert session.plan_source in ("manual", "auto")

    def test_session_start_clears_plan_marker(self, tmp_path: Path) -> None:
        """SessionStart clears its own stale marker (planSet'(identity) = zfalse)."""

        m_home, m_wt = _hint_mocks(tmp_path)
        with m_home, m_wt:
            write_plan_marker(_FAKE_WORKTREE, "sid-1", "stale plan")
            assert PlanGate.has(_FAKE_WORKTREE, "sid-1")
            with patch("biff.claude_code.hook.git_branch", return_value="main"):
                handle_session_start({"session_id": "sid-1"})
            assert not PlanGate.has(_FAKE_WORKTREE, "sid-1")

    def test_session_start_does_not_clear_sibling_identity(
        self, tmp_path: Path
    ) -> None:
        """A concurrent sibling session's marker survives another's SessionStart.

        This is the direct fix for om9's core mechanism: before scoping the
        marker by identity, every ``SessionStart`` unconditionally cleared
        the ONE shared marker file, revoking a plan another session's gate
        was already relying on.
        """

        m_home, m_wt = _hint_mocks(tmp_path)
        with m_home, m_wt:
            write_plan_marker(_FAKE_WORKTREE, "sid-sibling", "sibling's plan")
            with patch("biff.claude_code.hook.git_branch", return_value="main"):
                handle_session_start({"session_id": "sid-new"})
            assert PlanGate.has(_FAKE_WORKTREE, "sid-sibling")


class TestZSpecSessionEndCleanup:
    """Z spec §10 invariants 22-25: spInactive => biff state cleared.

    Session end cleanup happens in two layers:
    1. handle_session_end() (hook) — asks biffd to end the session
    2. MCP server lifespan — relay session, unread file, active marker

    These tests verify the hook layer. The lifespan layer is tested
    in the integration test suite.
    """

    @pytest.mark.parametrize(
        "handle_exists,daemon_running",
        [(False, True), (True, True), (True, False)],
    )
    @pytest.mark.usefixtures("monkeypatch")
    def test_off_checkout_ends_only_known_daemon_sessions(
        self,
        *,
        handle_exists: bool,
        daemon_running: bool,
        tmp_path: Path,
    ) -> None:
        data = {"session_id": "old-session"}
        handle = tmp_path / ".punt-labs/biff/sessions/old-session/handle"
        if handle_exists:
            handle.parent.mkdir(parents=True)
            handle.write_text("old")
        client = AsyncMock()
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("biff.claude_code.hook.is_biff_enabled", return_value=False),
            patch("biff.claude_code.hook.read_hook_input", return_value=data),
            patch(
                "biff.client.connection.DaemonClient.connect",
                return_value=client,
                side_effect=None if daemon_running else FileNotFoundError("no token"),
            ) as connect,
            patch("biff.client.host_link.DaemonNudge.for_host") as nudge,
            patch("biff.claude_code.hook.handle_session_end") as regular_end,
        ):
            run_session_end()
        regular_end.assert_not_called()
        nudge.assert_not_called()
        assert connect.await_count == int(handle_exists)
        if handle_exists and daemon_running:
            assert connect.call_args.kwargs["identity"].ends is True
            client.request.assert_awaited_once_with("end")
            assert not handle.exists()
        else:
            client.request.assert_not_awaited()
            assert handle.exists() == handle_exists

    def test_session_end_removes_active_marker(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Invariant 22-25: active session file is removed at end."""
        monkeypatch.setenv("HOME", str(tmp_path))
        key = _open_session_files(tmp_path, "sid-1", "my-repo")

        handle_session_end({"session_id": "sid-1"})

        # Active marker gone — session no longer visible to collision detection
        assert not (
            tmp_path / ".punt-labs" / "biff" / "active" / key.replace(":", "-")
        ).exists()

    def test_session_end_does_not_touch_other_repos(self, tmp_path: Path) -> None:
        """Only this repo's sessions are cleaned — invariant scoped per-repo."""
        active_dir = tmp_path / ".punt-labs" / "biff" / "active"
        active_dir.mkdir(parents=True)
        # Session for a different repo
        (active_dir / "kai-xyz99999").write_text("kai:xyz99999\nother-repo\n")

        fake_root = tmp_path / "my-repo"
        fake_root.mkdir()

        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            patch("biff.wire.git_root.find_git_root", return_value=fake_root),
            patch("biff.wire.git_repo.get_repo_slug", return_value=None),
        ):
            count = handle_session_end()

        assert count == 0
        # Other repo's session untouched
        assert (active_dir / "kai-xyz99999").exists()


# ── Lux consumer hooks ─────────────────────────────────────────────────


@contextmanager
def _beads_and_lux_on(root: Path) -> Generator[None]:
    """Make the checkout at *root* have ``.beads/`` and Lux display on."""
    (root / ".beads").mkdir()
    with (
        patch("biff.wire.git_root.find_git_root", return_value=root),
        patch("biff.wire._stdlib.is_lux_enabled", return_value=True),
    ):
        yield


class TestNoBeadsBoardHint:
    """No hint names a Lux beads board, which biff no longer points agents at."""

    @pytest.mark.parametrize(
        ("command", "stdout"),
        [
            ("bd create --title='Fix bug'", "\u2713 Created issue: biff-xyz"),
            ("bd close biff-abc", "\u2713 Closed biff-abc"),
            ("bd dep add biff-a biff-b", "\u2713 Dependency added"),
        ],
    )
    def test_bd_change_with_lux_says_nothing(
        self, tmp_path: Path, command: str, stdout: str
    ) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "tool_response": _bash_result(stdout),
        }
        with _beads_and_lux_on(tmp_path):
            assert handle_post_bash(data) is None

    def test_bead_claim_with_lux_names_only_plan(self, tmp_path: Path) -> None:
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {"command": "bd update biff-xyz --status=in_progress"},
            "tool_response": _bash_result("\u2713 Updated issue: biff-xyz"),
        }
        (repo := tmp_path / "repo").mkdir()
        m_home, m_wt = _hint_mocks(tmp_path)
        with _beads_and_lux_on(repo), m_home, m_wt:
            result = handle_post_bash(data)
        assert result is not None
        assert "/plan" in result
        assert "lux" not in result.lower()


class TestLuxPrDashboard:
    """Render PR dashboard in lux on PR creation."""

    def test_create_pr_with_lux_nudges_dashboard(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hooks"},
            "tool_response": json.dumps({"number": 42}),
        }
        with (
            patch("biff.client.markers.read_wall_marker", return_value=None),
            patch("biff.claude_code.hook.is_lux_enabled", return_value=True),
        ):
            result = handle_post_pr(data)
        assert result is not None
        assert "/lux:dashboard" in result
        assert "PR #42" in result

    def test_create_pr_no_lux_no_dashboard(self) -> None:
        data: dict[str, object] = {
            "tool_name": "mcp__github__create_pull_request",
            "tool_input": {"title": "feat: hooks"},
            "tool_response": json.dumps({"number": 42}),
        }
        with (
            patch("biff.client.markers.read_wall_marker", return_value=None),
            patch("biff.claude_code.hook.is_lux_enabled", return_value=False),
        ):
            result = handle_post_pr(data)
        assert result is not None
        assert "/lux:dashboard" not in result

    def test_merge_pr_no_dashboard(self) -> None:
        """Dashboard is only for PR creation, not merge."""
        data: dict[str, object] = {
            "tool_name": "mcp__github__merge_pull_request",
            "tool_input": {"pullNumber": 42, "commit_title": "feat: hooks"},
            "tool_response": "{}",
        }
        with (
            patch("biff.client.markers.read_wall_marker", return_value=None),
            patch("biff.claude_code.hook.is_lux_enabled", return_value=True),
        ):
            result = handle_post_pr(data)
        assert result is not None
        assert "/lux:dashboard" not in result


class TestIsLuxEnabled:
    """Unit tests for is_lux_enabled() YAML frontmatter parsing."""

    def test_lux_enabled(self, tmp_path: Path) -> None:
        """The personal display.local.md with display: "y"."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text('---\ndisplay: "y"\n---\n')
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is True

    def test_lux_disabled(self, tmp_path: Path) -> None:
        """display: "n" means lux is off."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text('---\ndisplay: "n"\n---\n')
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False

    def test_lux_no_config_file(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No display.local.md means lux is off, and that is not worth a warning."""
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False
        assert not caplog.records

    def test_lux_config_is_directory(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        config = tmp_path / ".punt-labs" / "local" / "lux" / "display.local.md"
        config.mkdir(parents=True)
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False
        assert str(config) in caplog.text

    def test_lux_no_frontmatter(self, tmp_path: Path) -> None:
        """Config file without --- frontmatter delimiters."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text('display: "y"\n')
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False

    def test_lux_missing_closing_delimiter(self, tmp_path: Path) -> None:
        """Frontmatter with opening --- but no closing ---."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text('---\ndisplay: "y"\n')
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False

    def test_lux_unquoted_value(self, tmp_path: Path) -> None:
        """display: y without quotes should still work."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text("---\ndisplay: y\n---\n")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is True

    def test_lux_single_quoted_value(self, tmp_path: Path) -> None:
        """display: \'y\' with single quotes."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text("---\ndisplay: 'y'\n---\n")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is True

    def test_lux_no_git_root(self) -> None:
        """No git root means lux is off."""
        with patch("biff.wire.git_root.find_git_root", return_value=None):
            assert is_lux_enabled() is False

    @pytest.mark.parametrize("content", ["", "---\n---\n"])
    def test_lux_empty_config(self, tmp_path: Path, content: str) -> None:
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text(content)
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False

    def test_lux_unreadable_config(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        config = lux_dir / "display.local.md"
        config.write_text('---\ndisplay: "y"\n---\n')
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with (
            patch("biff.wire.git_root.find_git_root", return_value=tmp_path),
            patch.object(Path, "read_text", side_effect=PermissionError("denied")),
        ):
            assert is_lux_enabled() is False
        assert str(config) in caplog.text

    def test_lux_undecodable_config(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        config = lux_dir / "display.local.md"
        config.write_bytes(b'---\ndisplay: "\xff"\n---\n')
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False
        assert str(config) in caplog.text

    def test_worktree_lookup_failure_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A worktree with no findable main checkout logs why, then reads its root."""
        (tmp_path / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n")
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with (
            patch("biff.wire.git_root.find_git_root", return_value=tmp_path),
            patch(
                "biff.wire._stdlib.git_repo.git_query",
                side_effect=OSError("git missing"),
            ),
        ):
            assert is_lux_enabled() is False
        assert "git missing" in caplog.text

    def test_worktree_git_failure_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        """git refusing the worktree list logs its exit status and complaint."""
        (tmp_path / ".git").write_text("gitdir: /elsewhere/.git/worktrees/wt\n")
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        failed = subprocess.CompletedProcess(
            args=["git"], returncode=128, stdout=b"", stderr=b"fatal: not a git repo"
        )
        with (
            patch("biff.wire.git_root.find_git_root", return_value=tmp_path),
            patch("biff.wire._stdlib.git_repo.git_query", return_value=failed),
        ):
            assert is_lux_enabled() is False
        assert "128" in caplog.text
        assert "not a git repo" in caplog.text

    @pytest.mark.parametrize(
        "text",
        ['---\ndisplay: "y"\n', "---\ntheme: dark\n---\n", 'display: "y"\n'],
    )
    def test_malformed_config_is_logged(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture, text: str
    ) -> None:
        """A preference file with no readable display setting reads as off, said."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text(text)
        caplog.set_level(logging.WARNING, logger="biff.wire._stdlib")
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is False
        assert "display.local.md" in caplog.text

    def test_bare_display_word_is_not_the_setting(self, tmp_path: Path) -> None:
        """Only a ``display:`` line sets display; a bare word above it is prose."""
        lux_dir = tmp_path / ".punt-labs" / "local" / "lux"
        lux_dir.mkdir(parents=True)
        (lux_dir / "display.local.md").write_text('---\ndisplay\ndisplay: "y"\n---\n')
        with patch("biff.wire.git_root.find_git_root", return_value=tmp_path):
            assert is_lux_enabled() is True


class TestIsErrorFlag:
    """is_error flag suppresses nudges on failed commands."""

    def test_is_error_prevents_claim_nudge(self, tmp_path: Path) -> None:
        """Bash tool with is_error=True should not nudge on a bead claim."""
        data: dict[str, object] = {
            "tool_name": "Bash",
            "tool_input": {
                "command": "bd update biff-abc --status=in_progress",
            },
            "tool_response": _bash_result("\u2713 Updated issue: biff-abc"),
            "is_error": True,
        }
        m_home, m_wt = _hint_mocks(tmp_path)
        with m_home, m_wt:
            result = handle_post_bash(data)
        assert result is None


# ── read_hook_input (non-blocking stdin) ───────────────────────────


class TestReadHookInput:
    """Tests for read_hook_input non-blocking stdin reads."""

    def test_empty_stdin_returns_empty(self) -> None:
        """No data on stdin returns {} without blocking."""
        r_fd, w_fd = os.pipe()
        r = os.fdopen(r_fd, "r")
        # Close write end immediately — EOF with no data.
        os.close(w_fd)
        with patch("sys.stdin", r):
            result = read_hook_input()
        r.close()
        assert result == {}

    def test_valid_json_parsed(self) -> None:
        """Valid JSON on stdin is parsed and returned."""
        r_fd, w_fd = os.pipe()
        os.write(w_fd, b'{"tool_name": "Edit"}\n')
        os.close(w_fd)
        r = os.fdopen(r_fd, "r")
        with patch("sys.stdin", r):
            result = read_hook_input()
        r.close()
        assert result == {"tool_name": "Edit"}

    def test_no_eof_does_not_hang(self) -> None:
        """Stdin with data but no EOF returns data without blocking.

        This is the regression test for the session resume hang:
        Claude Code pipes data but may not close the pipe.
        """
        r_fd, w_fd = os.pipe()
        os.write(w_fd, b'{"event": "resume"}\n')
        # Do NOT close w_fd — simulates open pipe without EOF.
        r = os.fdopen(r_fd, "r")
        with patch("sys.stdin", r):
            result = read_hook_input()
        r.close()
        os.close(w_fd)
        assert result == {"event": "resume"}

    def test_no_data_no_eof_returns_empty(self) -> None:
        """Open pipe with no data returns {} without blocking."""
        r_fd, w_fd = os.pipe()
        # Pipe open, no data written, no EOF.
        r = os.fdopen(r_fd, "r")
        with patch("sys.stdin", r):
            result = read_hook_input()
        r.close()
        os.close(w_fd)
        assert result == {}

    def test_invalid_json_returns_empty(self) -> None:
        """Invalid JSON on stdin returns {} gracefully."""
        r_fd, w_fd = os.pipe()
        os.write(w_fd, b"not json\n")
        os.close(w_fd)
        r = os.fdopen(r_fd, "r")
        with patch("sys.stdin", r):
            result = read_hook_input()
        r.close()
        assert result == {}


class TestPreToolStampDispatch:
    """``biff-hook claude-code pre-tool-stamp`` emits the stamped input."""

    def test_stamps_a_biff_tool_call_from_stdin(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:

        payload = {
            "session_id": "sess-1",
            "agent_id": "sub-1",
            "tool_name": "mcp__plugin_biff_tty__plan",
            "tool_input": {"message": "hi"},
        }
        monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        out = json.loads(capsys.readouterr().out)
        updated = out["hookSpecificOutput"]["updatedInput"]
        assert updated["_caller"] == {"session_id": "sess-1", "agent_id": "sub-1"}
        assert "permissionDecision" not in out["hookSpecificOutput"]
        assert not caplog.records

    @pytest.mark.parametrize(
        "identity",
        [{}, {"session_id": "private-login:bad"}, {"session_id": "sess-1"}],
    )
    def test_unavailable_caller_logs_safe_warning(
        self,
        identity: dict[str, str],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:

        payload: dict[str, object] = {
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {"message": "private-message"},
            **identity,
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        with patch("biff.client.caller_stamp.main_agent_id", return_value=None):
            _hook_entry._cc_pre_tool_stamp()
        spec = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny"
        (record,) = caplog.records
        assert record.name == "biff.client.caller_stamp"
        assert record.levelno == logging.WARNING
        assert record.getMessage() == (
            "Caller stamping denied: caller identity unavailable"
        )
        assert record.exc_info is None
        assert "private" not in caplog.text

    def test_runs_even_when_biff_is_not_enabled_in_the_repo(self) -> None:

        assert "pre-tool-stamp" in _hook_entry.UNGATED_CC_EVENTS

    def test_a_stamper_crash_fails_closed_with_the_cause(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        caplog: pytest.LogCaptureFixture,
    ) -> None:

        def _boom(_env: object) -> str | None:
            raise OSError("psutil exploded")

        monkeypatch.setattr("biff.client.caller_stamp.main_agent_id", _boom)
        payload: dict[str, object] = {
            "session_id": "s",
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {},
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        spec = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny"
        assert "psutil exploded" in spec["permissionDecisionReason"]
        (record,) = caplog.records
        assert record.levelno == logging.WARNING
        assert "psutil exploded" not in caplog.text
        assert record.exc_info is None

    def test_a_psutil_error_fails_closed_with_the_cause(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:

        def _boom(_env: object) -> str | None:
            raise psutil.Error("psutil refused")

        monkeypatch.setattr("biff.client.caller_stamp.main_agent_id", _boom)
        payload: dict[str, object] = {
            "session_id": "s",
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {},
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        spec = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny"
        assert "stamping hook failed" in spec["permissionDecisionReason"]

    @pytest.mark.parametrize(
        "fault",
        [RuntimeError("a bug"), TypeError("a broken psutil")],
        ids=["RuntimeError", "TypeError"],
    )
    def test_any_stamping_fault_denies_never_lets_the_call_through(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        fault: Exception,
    ) -> None:

        def _boom(_env: object) -> str | None:
            raise fault

        monkeypatch.setattr("biff.client.caller_stamp.main_agent_id", _boom)
        payload: dict[str, object] = {
            "session_id": "s",
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {},
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        spec = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny"
        assert str(fault) in spec["permissionDecisionReason"]

    def test_a_psutil_that_cannot_be_imported_fails_closed_with_the_cause(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # A broken psutil must reach the stamp's fail-closed handler, so the
        # import happens when the ancestors are listed, not when the module loads.
        monkeypatch.delitem(sys.modules, "biff.client.caller_stamp", raising=False)
        monkeypatch.setitem(sys.modules, "psutil", None)
        monkeypatch.setenv("CLAUDE_PID", "1")
        payload: dict[str, object] = {
            "session_id": "s",
            "tool_name": "mcp__plugin_biff_tty__who",
            "tool_input": {},
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        spec = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny"
        assert "psutil" in spec["permissionDecisionReason"]

    def test_a_stamper_crash_on_another_tool_leaves_it_untouched(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:

        def _boom(_env: object) -> str | None:
            raise OSError("psutil exploded")

        monkeypatch.setattr("biff.client.caller_stamp.main_agent_id", _boom)
        payload: dict[str, object] = {
            "session_id": "s",
            "tool_name": "mcp__other__x",
            "tool_input": {},
        }
        monkeypatch.setattr(
            "biff.claude_code._hook_entry.read_hook_input", lambda: payload
        )
        _hook_entry._cc_pre_tool_stamp()
        assert capsys.readouterr().out == ""
