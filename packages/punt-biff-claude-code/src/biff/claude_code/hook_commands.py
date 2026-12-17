"""The ``biff hook`` command group: typer commands over the hook handlers."""

from __future__ import annotations

import typer

from biff.claude_code.hints import (
    check_plan_hint,
    check_wall_hint,
    handle_post_checkout,
    handle_post_commit,
    handle_pre_push,
    read_pre_push_refs,
)
from biff.claude_code.hook import (
    handle_post_bash,
    handle_post_pr,
    handle_pre_compact,
    run_pre_tool_use,
    run_session_end,
    session_gate,
)
from biff.claude_code.hook_enablement import is_biff_enabled
from biff.claude_code.hook_output import (
    emit,
    hook_context,
    post_tool_use_context,
    read_hook_input,
)

__all__ = ["hook_app"]

hook_app = typer.Typer(
    help="Hook dispatchers (called by hook scripts, not by users).",
    no_args_is_help=True,
)
_cc_app = typer.Typer(help="Claude Code lifecycle hooks.", no_args_is_help=True)
_git_app = typer.Typer(help="Git lifecycle hooks.", no_args_is_help=True)
hook_app.add_typer(_cc_app, name="claude-code")
hook_app.add_typer(_git_app, name="git")


# ── Claude Code commands ─────────────────────────────────────────────


@_cc_app.command("pre-tool-use")
def _cc_pre_tool_use() -> None:
    """PreToolUse Edit|Write — gate on a set plan."""
    run_pre_tool_use()


@_cc_app.command("post-bash")
def _cc_post_bash() -> None:
    """PostToolUse Bash — bead claims and git checkout nudges."""
    if not is_biff_enabled():
        return
    data = read_hook_input()
    result = handle_post_bash(data) or check_plan_hint(data) or check_wall_hint(data)
    if result is not None:
        emit(post_tool_use_context(result))


@_cc_app.command("post-pr")
def _cc_post_pr() -> None:
    """PostToolUse GitHub PR — suggest /wall for create/merge."""
    if not is_biff_enabled():
        return
    data = read_hook_input()
    result = handle_post_pr(data)
    if result is not None:
        emit(post_tool_use_context(result))


@_cc_app.command("session-start")
def _cc_session_start() -> None:
    """SessionStart(startup) — auto-tty, plan from branch, check unread."""
    session_gate(resume=False)


@_cc_app.command("session-resume")
def _cc_session_resume() -> None:
    """SessionStart(resume/compact) — re-orient after context loss."""
    session_gate(resume=True)


@_cc_app.command("session-end")
def _cc_session_end() -> None:
    """SessionEnd — end the session through biffd."""
    if run_session_end():
        raise typer.Exit(1)


@_cc_app.command("pre-compact")
def _cc_pre_compact() -> None:
    """PreCompact — inject plan into additionalContext before compaction."""
    if is_biff_enabled():
        emit(hook_context("PreCompact", handle_pre_compact(read_hook_input())))


# ── Git commands ─────────────────────────────────────────────────────


@_git_app.command("post-checkout")
def _git_post_checkout(
    prev_head: str = typer.Argument("", help="Previous HEAD ref"),
    new_head: str = typer.Argument("", help="New HEAD ref"),
    branch_flag: str = typer.Argument("", help="1=branch checkout, 0=file"),
) -> None:
    """post-checkout — write plan hint from branch name."""
    del prev_head, new_head  # git passes them; only the branch flag matters
    if is_biff_enabled():
        handle_post_checkout(branch_flag)


@_git_app.command("post-commit")
def _git_post_commit() -> None:
    """post-commit — write plan hint with commit subject."""
    if is_biff_enabled():
        handle_post_commit()


@_git_app.command("pre-push")
def _git_pre_push(
    remote: str = typer.Argument("", help="Remote name"),
) -> None:
    """pre-push — suggest /wall for default branch pushes."""
    del remote  # git passes it; the refs come from stdin
    if is_biff_enabled():
        handle_pre_push(read_pre_push_refs())
