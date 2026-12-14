"""Hint files that git hooks write and Claude Code hooks read back.

A git hook runs outside any Claude session, so it leaves a one-line hint in a
repo-scoped directory; the next PostToolUse Bash call picks it up and nudges
the agent to set its plan or announce a push.
"""

from __future__ import annotations

import json
import logging
import pathlib
import re
import subprocess
import sys
from collections.abc import Callable

logger = logging.getLogger(__name__)

__all__ = [
    "check_plan_hint",
    "check_wall_hint",
    "expand_branch_plan",
    "git_branch",
    "handle_post_checkout",
    "handle_post_commit",
    "handle_pre_push",
    "read_pre_push_refs",
    "repo_common_root",
]


def _git_output(name: str, run: Callable[[], subprocess.CompletedProcess[str]]) -> str:
    """Return the stripped stdout of the git command *run* starts, or empty.

    A hook must never block the session, so a failure gives an empty answer; the
    warning is what says the answer is empty because git failed.
    """
    try:
        result = run()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        logger.warning("git %s could not run: %s", name, type(exc).__name__)
        return ""
    if result.returncode != 0:
        logger.warning("git %s exited %d", name, result.returncode)
        return ""
    return result.stdout.strip()


def git_branch() -> str:
    """Return the current git branch name, or empty string on failure."""
    return _git_output(
        "branch",
        lambda: subprocess.run(
            ["git", "branch", "--show-current"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        ),
    )


_BEAD_BRANCH_RE = re.compile(r"\b[a-z]+-[a-z0-9]{2,4}\b")


def expand_branch_plan(branch: str) -> str:
    """Build a plan string from a branch name.

    If the branch contains a task identifier, resolve
    the title.  Otherwise return the branch name as-is, prefixed
    with ``→`` to indicate automatic provenance.
    """
    from biff._stdlib import expand_bead_id  # noqa: PLC0415
    from biff.models import truncate_plan  # noqa: PLC0415

    m = _BEAD_BRANCH_RE.search(branch)
    return truncate_plan(f"→ {expand_bead_id(m.group()) if m else branch}")


def repo_common_root(data: dict[str, object] | None = None) -> str:
    """Resolve this repo's common root for the current hook invocation.

    Delegates to :func:`biff._stdlib.get_repo_common_root` — the parent
    of ``git rev-parse --git-common-dir``, which resolves to the same
    absolute path from the main checkout and every linked worktree,
    unlike ``git rev-parse --show-toplevel``'s nearest-worktree view.

    Prefers the hook's own delivered ``cwd`` (``data["cwd"]``) over the
    ambient process cwd when *data* is given: a dispatched subagent's
    hook subprocess does not always inherit its own assigned worktree as
    its ambient cwd, even when its own shell commands do.  With no *data*
    (a git hook, which never receives a Claude Code payload), resolves
    against the process's own cwd, which for a git hook subprocess is
    always correct.
    """
    from biff._stdlib import get_repo_common_root  # noqa: PLC0415

    cwd = data.get("cwd") if data else None
    return get_repo_common_root(cwd if isinstance(cwd, str) and cwd else None)


def _hint_dir(data: dict[str, object] | None = None) -> pathlib.Path:
    """Repo-scoped hint directory: ``~/.punt-labs/biff/hints/{hash}/``.

    Every linked worktree of a repo shares one hint directory (keyed on
    the repo-common-root, not the nearest worktree toplevel) — a repo and
    its worktrees are one coordination unit, not isolated islands.
    """
    from biff.markers import hint_dir as _markers_hint_dir  # noqa: PLC0415

    return _markers_hint_dir(repo_common_root(data))


def _plan_hint_path(data: dict[str, object] | None = None) -> pathlib.Path:
    """Repo-scoped plan hint file path."""
    return _hint_dir(data) / "plan-hint"


def handle_post_checkout(branch_flag: str) -> str | None:
    """Process git post-checkout — write plan hint for branch switches.

    Writes ``~/.punt-labs/biff/plan-hint`` with the expanded branch plan.
    The PostToolUse Bash handler picks up the hint on the next
    tool call and nudges Claude to set the plan.

    Returns the plan hint text, or ``None`` for file checkouts.
    """
    if branch_flag != "1":
        return None  # File checkout, not branch switch

    branch = git_branch()
    if not branch:
        return None

    hint = "" if branch in ("main", "master") else expand_branch_plan(branch)

    hint_path = _plan_hint_path()
    hint_path.parent.mkdir(parents=True, exist_ok=True)
    hint_path.write_text(f"{hint}\n")
    return hint or None


def check_plan_hint(data: dict[str, object] | None = None) -> str | None:
    """Check for a plan hint written by a git hook.

    Reads and deletes ``~/.punt-labs/biff/plan-hint``.  Returns an
    ``additionalContext`` string, or ``None`` if no hint exists.
    """
    hint_path = _plan_hint_path(data)
    if not hint_path.exists():
        return None
    try:
        content = hint_path.read_text().strip()
        hint_path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning(
            "plan hint %s could not be read and removed: %s",
            hint_path,
            type(exc).__name__,
        )
        return None

    if not content:
        return (
            "You switched to the default branch. "
            'Clear your plan: /plan with message="" and source="auto".'
        )
    safe = json.dumps(content, ensure_ascii=False)[1:-1]  # escape " and \
    return (
        "Your branch changed. Set your plan: "
        f'/plan with message="{safe}" and source="auto".'
    )


def _get_commit_subject() -> str:
    """Return the most recent commit's subject line, or empty on failure."""
    return _git_output(
        "log",
        lambda: subprocess.run(
            ["git", "log", "-1", "--format=%s"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        ),
    )


def handle_post_commit() -> str | None:
    """Process git post-commit — write plan hint with commit subject.

    Writes ``~/.punt-labs/biff/plan-hint`` with ``✓ <subject>``.  The PostToolUse
    Bash handler picks up the hint and nudges Claude to set the plan.

    Returns the plan hint text, or ``None`` if no subject found.
    """
    subject = _get_commit_subject()
    if not subject:
        return None

    from biff.models import truncate_plan  # noqa: PLC0415

    hint = truncate_plan(f"✓ {subject}")
    hint_path = _plan_hint_path()
    hint_path.parent.mkdir(parents=True, exist_ok=True)
    hint_path.write_text(f"{hint}\n")
    return hint


def _wall_hint_path(data: dict[str, object] | None = None) -> pathlib.Path:
    """Repo-scoped wall hint file path."""
    return _hint_dir(data) / "wall-hint"


def read_pre_push_refs() -> list[str]:
    """Read pre-push ref lines from stdin (git provides these)."""
    try:
        raw = sys.stdin.read()
        return raw.strip().splitlines() if raw.strip() else []
    except OSError as exc:
        logger.warning(
            "pre-push refs could not be read from stdin: %s", type(exc).__name__
        )
        return []


def handle_pre_push(ref_lines: list[str]) -> str | None:
    """Process git pre-push — suggest /wall for default branch pushes.

    Writes ``~/.punt-labs/biff/wall-hint`` when pushing to main/master.
    The PostToolUse Bash handler picks up the hint.

    Returns the wall hint text, or ``None`` for feature branch pushes.
    """
    for line in ref_lines:
        parts = line.split()
        if len(parts) >= 3:
            remote_ref = parts[2]
            if remote_ref in ("refs/heads/main", "refs/heads/master"):
                hint_path = _wall_hint_path()
                hint_path.parent.mkdir(parents=True, exist_ok=True)
                hint_path.write_text("Pushed to default branch\n")
                return "Pushed to default branch"
    return None


def check_wall_hint(data: dict[str, object] | None = None) -> str | None:
    """Check for a wall hint written by a git hook.

    Reads and deletes ``~/.punt-labs/biff/wall-hint``.  Returns an
    ``additionalContext`` string, or ``None`` if no hint exists.
    """
    hint_path = _wall_hint_path(data)
    if not hint_path.exists():
        return None
    try:
        hint_path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning(
            "wall hint %s could not be removed: %s", hint_path, type(exc).__name__
        )
        return None
    return (
        "You just pushed to the default branch. "
        "Consider announcing to the team: "
        '/wall "<summary of what shipped>" 10m'
    )
