"""Lightweight hook entry point — bypasses full CLI import chain.

The ``biff`` CLI (``__main__.py``) imports the entire application:
nats, pydantic, fastmcp, typer, server, commands — ~4.7s of module
load before a single line of handler code runs.

This module is the dispatcher for ``biff-hook``.  It imports the typer-free
handlers in ``biff.claude_code.hook`` and the stdlib-only
``biff.claude_code.hints`` (the git-hook path), and dispatches directly to
handler functions.  Typer (``biff.claude_code.hook_commands``) loads only when
the arguments are not an event, so a hook avoids the full dependency tree.

Import cost: ~0.2s (typer) vs ~4.7s (full CLI) for the CLI; a hook pays neither.
"""

from __future__ import annotations

import importlib
import os
import sys
from collections.abc import Callable
from typing import cast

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
from biff.client import caller_stamp

_COMMANDS_MODULE = "biff.claude_code.hook_commands"


def main() -> None:
    """Dispatch hook commands via sys.argv — no typer overhead for simple cases."""
    args = sys.argv[1:]
    if len(args) < 2:
        # Fall back to full typer CLI for help, errors, etc.  Typer is loaded
        # only here: it is most of the import cost this entry point avoids.
        commands = importlib.import_module(_COMMANDS_MODULE)
        cast("Callable[[], None]", commands.hook_app)()
        return

    layer, event = args[0], args[1]
    extra = args[2:]

    if layer == "claude-code":
        _dispatch_cc(event)
    elif layer == "git":
        _dispatch_git(event, extra)
    else:
        sys.exit(f"Unknown hook layer: {layer}")


# ── Claude Code dispatch ─────────────────────────────────────────────


def _cc_session_start() -> None:
    session_gate(resume=False)


def _cc_session_resume() -> None:
    session_gate(resume=True)


def _cc_session_end() -> None:
    if run_session_end():
        sys.exit(1)


def _cc_pre_tool_use() -> None:
    run_pre_tool_use()


def _stamp_faults() -> tuple[type[Exception], ...]:
    """Return what stamping a call can raise: a failed import, I/O, or psutil.

    psutil is named only when it loads, and not before a fault: loading it is
    what makes a hook slow, and a psutil that cannot load is already an
    ``ImportError``.
    """
    faults = (ImportError, OSError, ValueError)
    try:
        psutil = importlib.import_module("psutil")
    except ImportError:
        return faults
    return (*faults, cast("type[Exception]", psutil.Error))


def _cc_pre_tool_stamp() -> None:
    data = read_hook_input()
    try:
        stamper = caller_stamp.CallerStamper(caller_stamp.main_agent_id(os.environ))
        result = stamper.stamp(data)
    except _stamp_faults() as exc:  # hook boundary: fail closed, never crash
        tool = data.get("tool_name")
        if not isinstance(tool, str) or not caller_stamp.BIFF_TOOL_RE.fullmatch(tool):
            return
        result = caller_stamp.stamp_failure(tool, exc)
    if result is not None:
        emit(result)


def _cc_post_bash() -> None:
    data = read_hook_input()
    result = handle_post_bash(data) or check_plan_hint() or check_wall_hint()
    if result is not None:
        emit(post_tool_use_context(result))


def _cc_post_pr() -> None:
    data = read_hook_input()
    result = handle_post_pr(data)
    if result is not None:
        emit(post_tool_use_context(result))


def _cc_pre_compact() -> None:
    result = handle_pre_compact(read_hook_input())
    emit(hook_context("PreCompact", result))


_CC_HANDLERS: dict[str, Callable[[], None]] = {
    "session-start": _cc_session_start,
    "session-resume": _cc_session_resume,
    "session-end": _cc_session_end,
    "pre-tool-use": _cc_pre_tool_use,
    "pre-tool-stamp": _cc_pre_tool_stamp,
    "post-bash": _cc_post_bash,
    "post-pr": _cc_post_pr,
    "pre-compact": _cc_pre_compact,
}


# Events that run whether or not biff is enabled in the repo: the stamping hook
# serves biff's MCP tools, which a user can call from any repo, and an
# unstamped call is refused by the server.  SessionEnd also runs in a disabled
# checkout, to end a session biffd still holds (run_session_end decides which).
# The plan gate reads the markers itself: it must deny, not skip, when it cannot.
# SessionStart reads them itself too, to tell the session which one it cannot.
UNGATED_CC_EVENTS = frozenset(
    {"pre-tool-stamp", "session-end", "pre-tool-use", "session-start", "session-resume"}
)


def _dispatch_cc(event: str) -> None:
    """Dispatch Claude Code lifecycle hooks."""
    handler = _CC_HANDLERS.get(event)
    if handler is None:
        sys.exit(f"Unknown claude-code event: {event}")

    # Gate: skip if biff not enabled in this repo.
    if event not in UNGATED_CC_EVENTS and not is_biff_enabled():
        return

    handler()


# ── Git dispatch ─────────────────────────────────────────────────────


def _dispatch_git(event: str, extra: list[str]) -> None:
    """Dispatch git lifecycle hooks."""
    if not is_biff_enabled():
        return

    if event == "post-checkout":
        branch_flag = extra[2] if len(extra) >= 3 else ""
        handle_post_checkout(branch_flag)

    elif event == "post-commit":
        handle_post_commit()

    elif event == "pre-push":
        ref_lines = read_pre_push_refs()
        handle_pre_push(ref_lines)

    else:
        sys.exit(f"Unknown git event: {event}")
