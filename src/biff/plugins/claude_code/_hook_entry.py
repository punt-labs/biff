"""Lightweight hook entry point — bypasses full CLI import chain.

The ``biff`` CLI (``__main__.py``) imports the entire application:
nats, pydantic, fastmcp, typer, server, commands — ~4.7s of module
load before a single line of handler code runs.

This module is the dispatcher for ``biff-hook``, which imports only
``biff.plugins.claude_code.hook`` (typer + stdlib) and the stdlib-only
``biff.plugins.claude_code.hints`` (the git-hook path), and dispatches directly to
handler functions.  Hook handlers use lazy imports from ``biff._stdlib``
(stdlib-only) and ``biff.markers`` (stdlib-only), avoiding the full
dependency tree entirely.

Import cost: ~0.2s (typer) vs ~4.7s (full CLI).
"""

# pyright: reportPrivateUsage=false
# This module is an internal companion to biff.plugins.claude_code.hook — cross-module
# access to _-prefixed helpers is intentional, not a violation.

from __future__ import annotations

import sys
from collections.abc import Callable

from biff.plugins.claude_code.hints import (
    check_plan_hint,
    check_wall_hint,
    handle_post_checkout,
    handle_post_commit,
    handle_pre_push,
    read_pre_push_refs,
)


def main() -> None:
    """Dispatch hook commands via sys.argv — no typer overhead for simple cases."""
    args = sys.argv[1:]
    if len(args) < 2:
        # Fall back to full typer CLI for help, errors, etc.
        from biff.plugins.claude_code.hook import hook_app  # noqa: PLC0415

        hook_app()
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
    from biff.plugins.claude_code import hook  # noqa: PLC0415

    hook._session_gate(resume=False)


def _cc_session_resume() -> None:
    from biff.plugins.claude_code import hook  # noqa: PLC0415

    hook._session_gate(resume=True)


def _cc_session_end() -> None:
    from biff.plugins.claude_code.hook import run_session_end  # noqa: PLC0415

    if run_session_end():
        sys.exit(1)


def _cc_pre_tool_use() -> None:
    from biff.plugins.claude_code import hook  # noqa: PLC0415

    hook.cc_pre_tool_use()


def _cc_pre_tool_stamp() -> None:
    import os  # noqa: PLC0415

    from biff.caller_stamp import (  # noqa: PLC0415
        BIFF_TOOL_RE,
        CallerStamper,
        main_agent_id,
        stamp_failure,
    )
    from biff.plugins.claude_code.hook import _emit, _read_hook_input  # noqa: PLC0415

    data = _read_hook_input()
    try:
        result = CallerStamper(main_agent_id(os.environ)).stamp(data)
    except Exception as exc:  # noqa: BLE001 - hook boundary: fail closed, never crash
        tool = data.get("tool_name")
        if not isinstance(tool, str) or not BIFF_TOOL_RE.fullmatch(tool):
            return
        result = stamp_failure(tool, exc)
    if result is not None:
        _emit(result)


def _cc_post_bash() -> None:
    from biff.plugins.claude_code.hook import (  # noqa: PLC0415
        _emit,
        _post_tool_use_context,
        _read_hook_input,
        handle_post_bash,
    )

    data = _read_hook_input()
    result = handle_post_bash(data) or check_plan_hint() or check_wall_hint()
    if result is not None:
        _emit(_post_tool_use_context(result))


def _cc_post_pr() -> None:
    from biff.plugins.claude_code.hook import (  # noqa: PLC0415
        _emit,
        _post_tool_use_context,
        _read_hook_input,
        handle_post_pr,
    )

    data = _read_hook_input()
    result = handle_post_pr(data)
    if result is not None:
        _emit(_post_tool_use_context(result))


def _cc_pre_compact() -> None:
    from biff.plugins.claude_code import hook  # noqa: PLC0415

    result = hook.handle_pre_compact(hook._read_hook_input())
    hook._emit(hook._hook_context("PreCompact", result))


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
    from biff.plugins.claude_code.hook import _is_biff_enabled  # noqa: PLC0415

    if event not in UNGATED_CC_EVENTS and not _is_biff_enabled():
        return

    handler()


# ── Git dispatch ─────────────────────────────────────────────────────


def _dispatch_git(event: str, extra: list[str]) -> None:
    """Dispatch git lifecycle hooks."""
    from biff.plugins.claude_code.hook import (  # noqa: PLC0415
        _is_biff_enabled,
    )

    if not _is_biff_enabled():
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
