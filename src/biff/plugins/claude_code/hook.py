"""Hook dispatcher for biff lifecycle events (DES-017).

All hook shell scripts delegate to ``biff hook <layer> <event>``.
Business logic lives here in versioned Python; shell scripts are
thin dispatchers with only a fast ``config.local.yaml`` existence gate.

Layer 1: Claude Code hooks — capture agent lifecycle events.
Layer 2: Git hooks — capture code lifecycle events.
"""

from __future__ import annotations

import json
import logging
import os
import re
import select
import sys
from typing import TYPE_CHECKING, cast

import typer

from biff.client.markers import PlanGate
from biff.plugins.claude_code.collisions import detect_collisions
from biff.plugins.claude_code.hints import (
    check_plan_hint,
    check_wall_hint,
    expand_branch_plan,
    git_branch,
    handle_post_checkout,
    handle_post_commit,
    handle_pre_push,
    read_pre_push_refs,
    repo_common_root,
)
from biff.plugins.claude_code.marker_note import UnreadableMarkerNote
from biff.plugins.claude_code.session_errors import SessionNotEndedError
from biff.wire.unloggable import UnloggableError

if TYPE_CHECKING:
    from biff.plugins.claude_code.session_lifecycle import SessionLifecycle

logger = logging.getLogger(__name__)

# ── CLI structure ────────────────────────────────────────────────────

hook_app = typer.Typer(
    help="Hook dispatchers (called by hook scripts, not by users).",
    no_args_is_help=True,
)
_cc_app = typer.Typer(help="Claude Code lifecycle hooks.", no_args_is_help=True)
_git_app = typer.Typer(help="Git lifecycle hooks.", no_args_is_help=True)
hook_app.add_typer(_cc_app, name="claude-code")
hook_app.add_typer(_git_app, name="git")


# ── Shared helpers ───────────────────────────────────────────────────


def _biff_enablement() -> bool:
    """Check the enablement markers (lazy import).

    Raises:
        OSError: A marker's directory cannot be searched.
    """
    from biff.wire._stdlib import is_enabled
    from biff.wire.git_root import find_git_root

    return (root := find_git_root()) is not None and is_enabled(root)


def _is_biff_enabled() -> bool:
    """Check the enablement markers; a hook cannot fail a call, so say and be off."""
    try:
        return _biff_enablement()
    except OSError as exc:
        logger.warning("biff cannot read %s: %s", exc.filename, exc.strerror)
        return False


def _has_beads() -> bool:
    """Check whether beads is available (``.beads/`` exists in git root)."""
    from biff.wire.git_root import find_git_root

    return (root := find_git_root()) is not None and (root / ".beads").is_dir()


def _is_lux_enabled() -> bool:
    """Check whether lux display mode is enabled (delegates to _stdlib)."""
    from biff.wire._stdlib import is_lux_enabled
    from biff.wire.git_root import find_git_root

    return (root := find_git_root()) is not None and is_lux_enabled(root)


def _read_hook_input() -> dict[str, object]:
    """Read JSON hook payload from stdin (non-blocking).

    Uses ``select`` + ``os.read`` to avoid blocking forever when the
    caller does not close the stdin pipe.  Never calls
    ``sys.stdin.read()`` which blocks until EOF.

    Strategy: wait up to 100ms for initial data, then read available
    bytes in chunks with a 50ms inter-chunk timeout.  Stops as soon
    as no more data arrives — does not require EOF.
    """
    try:
        # Wait up to 100ms for initial data.
        if not select.select([fd := sys.stdin.fileno()], [], [], 0.1)[0]:
            return {}
        # Read available data in chunks (50ms inter-chunk timeout).
        chunks: list[bytes] = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
            if not select.select([fd], [], [], 0.05)[0]:
                break
        if not (raw := b"".join(chunks).decode()).strip():
            return {}
        data = json.loads(raw)
        if isinstance(data, dict):
            return cast("dict[str, object]", data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass
    except (OSError, ValueError):
        logger.error("hook_input_read_failed")
        return {}
    logger.warning("hook_input_malformed")
    return {}


def _emit(output: dict[str, object]) -> None:
    """Write JSON hook response to stdout."""
    json.dump(output, sys.stdout)
    sys.stdout.write("\n")


def _hook_context(event: str, context: str) -> dict[str, object]:
    """Build hook output with ``additionalContext`` for any event."""
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": context,
        }
    }


def _post_tool_use_context(context: str) -> dict[str, object]:
    """Build PostToolUse hook output with ``additionalContext`` only."""
    return _hook_context("PostToolUse", context)


def _parse_tool_response(raw: object) -> dict[str, object]:
    """Parse ``tool_response`` which may be a JSON string or dict."""
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return cast("dict[str, object]", parsed)
        except json.JSONDecodeError:
            pass
        return {}
    if isinstance(raw, dict):
        return cast("dict[str, object]", raw)
    return {}


# ── Handlers (pure functions, testable without I/O) ──────────────────


def _pre_tool_use_deny(reason: str) -> dict[str, object]:
    """Build a PreToolUse hard-deny response carrying *reason*.

    ``permissionDecision: "deny"`` blocks the Edit/Write outright and
    feeds *reason* back to the model via ``permissionDecisionReason``
    (DES-026) — the field name Claude Code actually reads.  Unlike
    ``ask`` (DES-031) a deny never raises a user-facing permission
    prompt; the block is silent to the operator and the model
    self-corrects by following the instructions in *reason*.
    """
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _has_active_session() -> bool:
    """Check whether any biff MCP server session is active."""
    from biff.wire._stdlib import active_dir

    adir = active_dir()
    return adir.is_dir() and any(f.is_file() for f in adir.iterdir())


def _resolve_identity(data: dict[str, object]) -> str | None:
    """Resolve the caller's preferred plan-gate identity from a hook payload.

    Prefers ``agent_id`` over ``session_id`` when both are present: an
    in-process dispatched subagent shares its leader's OS ``claude``
    process (and therefore the leader's ``session_id``), but Claude Code
    delivers the subagent's *own* ``agent_id`` on its tool-call payloads,
    distinct from the leader's top-level ``session_id``.  ``None`` when
    neither is present — headless/CI/SDK contexts with no Claude session
    at all — and the marker degrades to the shared, unscoped bucket.
    """
    for key in ("agent_id", "session_id"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def handle_pre_tool_use(data: dict[str, object]) -> dict[str, object] | None:
    """Hard-gate Edit/Write on a set plan.

    Returns a ``permissionDecision: "deny"`` response that blocks the
    edit when no plan is set, or ``None`` to allow (exit 0, no output).
    The deny reason instructs the agent how to unblock — set a plan — so
    the gate *drives* the workflow rather than merely whispering a
    reminder.

    This conforms the code to the ``claude-code-biff.tex`` Z model:
    ``PreToolHookAllow`` is enabled for edit tools only when
    ``planSet = ztrue``; every other state yields ``PreToolHookDeny``,
    which blocks the edit (proven exhaustively with ProB — the model is
    the authority the code obeys).

    Identity resolution reads a preference ladder — ``agent_id`` first,
    ``session_id`` second — of *this caller's own* identities: a
    dispatched subagent's ``Bash``-invoked ``biff plan`` writes under the
    leader's ``session_id`` (no channel today for a subagent's ``Bash``
    to learn its own ``agent_id``), so an ``agent_id``-only read would
    permanently deny every subagent edit. Never any-identity-in-worktree
    — a sibling session's marker never satisfies this caller's gate; the
    fallback closes DES-054 RISK-2 without weakening om9's scoping.

    Two states allow gracefully rather than deny, because a hard block in
    either would strand the agent on state the gate cannot reason about:

    1. No active biff session — no session state at all.
    2. An identity-less payload (headless/CI/SDK) whose repo-common-root is
       unresolvable (``get_repo_common_root`` returned ``""``: git
       unavailable, timed out, or a cwd briefly not a repo).  Only the
       shared bucket is repo-scoped, and every unresolved root collapses
       onto the one shared ``default`` hint bucket, so denying would block
       the whole editing surface on a transient git outage AND let one
       repo's ``default``-bucket plan satisfy another's gate (the
       cross-repo contamination ``markers.hint_dir`` warns about).  With
       no repo to key on, the gate has no marker store of its own to
       consult, so it allows and leaves the warning as the diagnostic
       trail.

    An identified caller never takes the second exit: its marker is keyed by
    identity alone, so an unresolved root costs it nothing and the gate
    checks its own marker, denying when there is none.
    """
    if not _has_active_session():
        return None

    root = repo_common_root(data)
    gate = PlanGate.for_payload(root, data)
    if not root and gate.is_identity_less:
        logger.warning(
            "plan gate: repo-common-root unresolved; allowing edit rather "
            "than wedging on the shared default bucket"
        )
        return None

    if not gate.has_plan():
        gate.log_skipped_shared()
        logger.warning("Plan gate denied edit: no plan for this session")
        if gate.log_legacy():
            return _pre_tool_use_deny(
                "Blocked: a plan was written by an older biff MCP server that "
                "this gate cannot read. Reconnect the biff MCP server (/mcp) "
                "or run `biff plan` from a shell, then retry the edit."
            )
        return _pre_tool_use_deny(
            "Blocked: editing files requires a plan. "
            "Run /plan <what you're working on>, then retry the edit."
        )
    gate.renew()
    return None


_BEAD_CLAIM_RE = re.compile(r"\bbd\s+update.*--status[=\s]in_progress")
_BEAD_MUTATE_RE = re.compile(r"\bbd\s+(create|update|close|dep)\b")

_LUX_BEADS_REFRESH = (
    "Beads state changed. If lux is showing the beads board, "
    "refresh it now with /lux:beads."
)


def handle_post_bash(data: dict[str, object]) -> str | None:
    """Process PostToolUse Bash — nudge on bead claims and mutations.

    Biff does not depend on beads: the gate is plan-only (DES-051) and
    this handler holds no gate state.  It only emits soft nudges — a
    dotplan reminder on a bead claim, and a lux beads-board refresh when
    lux is showing.

    Returns an ``additionalContext`` string, or ``None`` to stay silent.
    """
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    ti = cast("dict[str, object]", tool_input)
    command = ti.get("command", "")
    if not isinstance(command, str):
        return None

    response = data.get("tool_response", "")
    is_error = data.get("is_error", False)
    is_success = not is_error and isinstance(response, str) and "\u2713" in response

    # Bead claim — nudge Claude to set its dotplan.
    if _BEAD_CLAIM_RE.search(command) and is_success:
        nudge = (
            "You just claimed a bead. Set your dotplan so teammates can see "
            "what you are working on: /plan <bead-id>: <short description>. "
            "Example: /plan biff-dm8: Fix status bar line 2 height"
        )
        lux = _lux_beads_nudge()
        return f"{nudge} {lux}" if lux else nudge

    # Any other bead state change (close, status transition, create, dep) —
    # refresh the lux beads board if it is showing.
    if _BEAD_MUTATE_RE.search(command) and is_success:
        return _lux_beads_nudge()

    return None


def _lux_beads_nudge() -> str | None:
    """Return lux beads board refresh nudge if lux + beads are both active."""
    return _LUX_BEADS_REFRESH if _has_beads() and _is_lux_enabled() else None


def _parse_pr_event(data: dict[str, object]) -> tuple[str, str, object] | None:
    """Extract (bare_tool, message, pr_number) from a PR call, else ``None``."""
    tool_name = data.get("tool_name", "")
    if not isinstance(tool_name, str):
        return None
    bare = tool_name.rsplit("__", maxsplit=1)[-1]
    if not isinstance(tool_input := data.get("tool_input"), dict):
        return None
    ti = cast("dict[str, object]", tool_input)

    if bare == "create_pull_request":
        return _created_pr_event(ti, data)
    if bare == "merge_pull_request":
        return _merged_pr_event(ti)
    return None


def _created_pr_event(
    ti: dict[str, object], data: dict[str, object]
) -> tuple[str, str, object] | None:
    """Return the event for a ``create_pull_request`` call, or ``None``."""
    title = ti.get("title", "")
    if not isinstance(title, str) or not title:
        return None
    pr_num = _parse_tool_response(data.get("tool_response")).get("number")
    event = "create_pull_request", f"Created PR #{pr_num}: {title}", pr_num
    return None if pr_num is None else event


def _merged_pr_event(ti: dict[str, object]) -> tuple[str, str, object] | None:
    """Return the event for a ``merge_pull_request`` call, or ``None``."""
    pr_num = ti.get("pullNumber") or ti.get("pull_number")
    if not pr_num:
        return None
    title = ti.get("commit_title", "")
    named = f": {title}" if isinstance(title, str) and title else ""
    return "merge_pull_request", f"Merged PR #{pr_num}{named}", pr_num


def handle_post_pr(data: dict[str, object]) -> str | None:
    """Process PostToolUse GitHub PR — detect create/merge.

    Returns an ``additionalContext`` string, or ``None`` to stay silent.
    """
    parsed = _parse_pr_event(data)
    if parsed is None:
        return None
    bare, msg, pr_num = parsed

    # Escape message for safe inclusion in a /wall command.
    escaped_msg = json.dumps(msg, ensure_ascii=False)[1:-1]

    # Check if a wall is already active to avoid redundant suggestions.
    from biff.client.markers import read_wall_marker

    wall_active = read_wall_marker(repo_common_root(data)) is not None

    parts: list[str] = []

    if not wall_active:
        parts.append("This team uses biff for communication.")
        parts.append(f'Consider announcing to the team: /wall "{escaped_msg}" 10m')

    # Lux PR dashboard.
    if _is_lux_enabled() and bare == "create_pull_request":
        parts.append(
            "Lux is active — render a PR dashboard with /lux:dashboard "
            f"showing PR #{pr_num} status, CI checks, and review state."
        )

    return " ".join(parts) if parts else None


def _lifecycle(data: dict[str, object]) -> SessionLifecycle:
    """Return the handler of a session hook payload (lazy: it loads biffd's client)."""
    from biff.plugins.claude_code.session_lifecycle import (
        SessionLifecycle,
    )

    return SessionLifecycle(data)


def _open_session(data: dict[str, object]) -> str:
    """Register the Claude session named by the SessionStart payload.

    SessionStart is the harness declaring ``session_id`` to biff, so this is
    where the durable record is opened.  A failure must never break session
    startup: it is logged, and returned as one sentence for the model, because
    the hook's stderr goes nowhere and a session that did not open has no
    presence until something repairs it.  An empty string means it opened.
    """
    try:
        return _lifecycle(data).open()
    except Exception as exc:
        logger.warning(
            "Failed to open session at SessionStart: %s",
            UnloggableError.loggable(exc),
            exc_info=UnloggableError.traceable(exc),
        )
        return (
            f"biff could not open this session ({type(exc).__name__}: {exc}). "
            "Run biff doctor; biff install installs and starts biffd."
        )


def handle_session_start(data: dict[str, object] | None = None) -> str:
    """Build SessionStart(startup) additionalContext.

    Always returns context — at minimum, a /tty nudge.
    Reads the git branch and suggests /plan with auto source.
    Clears *this session's own* stale plan marker so the PreToolUse gate
    starts fresh for it — a new session inherits no plan (Z
    ``StartSession``: ``planSet'(identity) = zfalse``, scoped to the
    starting session's own key only).  A concurrent sibling session's
    marker, keyed under its own identity, is untouched — the direct fix
    for om9's core mechanism ("one session's start wipes every session's
    marker").
    """
    from biff.client.markers import read_wall_marker

    data = data or {}
    worktree = repo_common_root(data)
    PlanGate.clear(worktree, _resolve_identity(data))

    parts: list[str] = [
        "Biff session starting.",
        "Call /tty to name this session (auto-assigns ttyN).",
    ]

    branch = git_branch()
    if branch:
        plan_text = expand_branch_plan(branch)
        safe = json.dumps(plan_text, ensure_ascii=False)[1:-1]  # escape " and \
        parts.append(
            f"Set your plan from the current branch: "
            f'/plan with message="{safe}" and source="auto".'
        )
    else:
        parts.append(
            "Set your plan with /plan to show teammates what you're working on."
        )

    parts.append("Check /read for unread messages.")

    # Load active wall broadcast.
    wall_text = read_wall_marker(worktree)
    if wall_text:
        parts.append(f"Active wall: {wall_text}")

    collisions = detect_collisions(data)
    if collisions:
        keys = ", ".join(collisions)
        n = len(collisions)
        parts.append(
            f"\u26a0 {n} other session(s) active in this worktree ({keys}). "
            "Run /who to check what others are working on before claiming work. "
            "Set /plan before beginning to avoid duplicate effort. "
            "Consider /write to negotiate file ownership, "
            "or use a git worktree for isolation."
        )

    return " ".join(parts)


def handle_session_resume() -> str:
    """Build SessionStart(resume|compact) additionalContext.

    Re-orients Claude after context compaction or resume.
    """
    return "Biff session resumed. Check /read for unread messages."


def handle_pre_compact(data: dict[str, object] | None = None) -> str:
    """Build PreCompact additionalContext.

    Injects the current plan into additionalContext so the model
    retains awareness of what it was working on after compaction.  An
    identified session's plan is read by identity alone; an identity-less
    caller's shared-bucket plan needs a resolved repo root.
    """
    from biff.client.markers import read_plan_marker

    data = data or {}
    identity = _resolve_identity(data)
    root = repo_common_root(data)
    # Only the identity-less shared bucket is repo-scoped; an identified plan is
    # readable whether or not the root resolved.
    if root or identity is not None:
        plan_text = read_plan_marker(root, identity)
        if plan_text:
            return f"Current biff plan: {plan_text}. Check /read for unread messages."
    return "Biff session resumed after compaction. Check /read for unread messages."


def handle_session_end(data: dict[str, object] | None = None) -> int:
    """End the session of the SessionEnd payload through biffd.

    The session's own plan marker goes only once biffd accepts the end as the
    current run's: a late exit of a replaced run, a refusal or an unreachable
    biffd must not erase a resumed run's plan.  When biffd cannot be reached the
    session's local files are removed and its presence row waits for biffd's
    retention sweep.

    Returns the number of sessions biffd ended.

    Raises:
        SessionNotEndedError: biffd refused the end, or did not confirm it (then
            the outcome is unknown: biffd may have ended the session).
    """
    data = data or {}
    if ended := _lifecycle(data).end():
        PlanGate.clear(repo_common_root(data), _resolve_identity(data))
    return ended


# ── Claude Code commands ─────────────────────────────────────────────


@_cc_app.command("pre-tool-use")
def cc_pre_tool_use() -> None:
    """PreToolUse Edit|Write — gate on a set plan.

    Fails *closed*: if the gate cannot evaluate its condition (an
    unexpected error reading the plan marker, or an enablement marker biff
    may not read), it denies rather than lets the edit through.  A hard
    control that silently grants access on error is the same bug as no
    control at all (DES-051).
    """
    try:
        enabled = _biff_enablement()
    except OSError as exc:
        logger.warning("Plan gate cannot read %s: %s", exc.filename, exc.strerror)
        _emit(
            _pre_tool_use_deny(
                f"Blocked: biff cannot read {exc.filename}: {exc.strerror}. "
                "Fix its permissions, then retry the edit."
            )
        )
        return
    if not enabled:
        return
    try:
        result = handle_pre_tool_use(_read_hook_input())
    except Exception:
        logger.warning("Plan gate evaluation failed; denying", exc_info=True)
        result = _pre_tool_use_deny(
            "Blocked: could not verify plan state. "
            "Run /plan <what you're working on>, then retry the edit."
        )
    if result is not None:
        _emit(result)


@_cc_app.command("post-bash")
def _cc_post_bash() -> None:
    """PostToolUse Bash — bead claims and git checkout nudges."""
    if not _is_biff_enabled():
        return
    data = _read_hook_input()
    result = handle_post_bash(data) or check_plan_hint(data) or check_wall_hint(data)
    if result is not None:
        _emit(_post_tool_use_context(result))


@_cc_app.command("post-pr")
def _cc_post_pr() -> None:
    """PostToolUse GitHub PR — suggest /wall for create/merge."""
    if not _is_biff_enabled():
        return
    data = _read_hook_input()
    result = handle_post_pr(data)
    if result is not None:
        _emit(_post_tool_use_context(result))


def _run_session_start(*, resume: bool) -> None:
    from biff.plugins.claude_code.session_output import with_channel_warning

    data = _read_hook_input()
    note = _open_session(data)
    context = handle_session_resume() if resume else handle_session_start(data)
    if note:
        context = f"{context} {note}"
    _emit(with_channel_warning(_hook_context("SessionStart", context), data))


def _session_gate(*, resume: bool) -> None:
    """Start the session where biff is on; where a marker is unreadable, say so.

    The other hooks stay quiet then, so this context is the one place a session
    learns why biff is off.
    """
    try:
        enabled = _biff_enablement()
    except OSError as exc:
        if note := UnreadableMarkerNote(exc).report():
            _emit(_hook_context("SessionStart", note))
        return
    if enabled:
        _run_session_start(resume=resume)


@_cc_app.command("session-start")
def cc_session_start() -> None:
    """SessionStart(startup) — auto-tty, plan from branch, check unread."""
    _session_gate(resume=False)


@_cc_app.command("session-resume")
def cc_session_resume() -> None:
    """SessionStart(resume/compact) — re-orient after context loss."""
    _session_gate(resume=True)


def run_session_end() -> bool:
    """End the session the hook payload names; return whether it was left open.

    An enabled checkout ends it as always.  A disabled one ends only a session
    biffd already holds, so mail waiting for a user who disabled biff and left is
    forwarded to the mailbox at exit, not at retention cleanup.  The installed
    entry point and the Typer command both route through here.
    """
    data = _read_hook_input()
    try:
        if _is_biff_enabled():
            handle_session_end(data)
        else:
            _lifecycle(data).end_known_daemon_session()
    except SessionNotEndedError:
        return True  # the cause is on stderr and in the log already
    return False


@_cc_app.command("session-end")
def cc_session_end() -> None:
    """SessionEnd — end the session through biffd."""
    if run_session_end():
        raise typer.Exit(1)


@_cc_app.command("pre-compact")
def _cc_pre_compact() -> None:
    """PreCompact — inject plan into additionalContext before compaction."""
    if _is_biff_enabled():
        _emit(_hook_context("PreCompact", handle_pre_compact(_read_hook_input())))


# ── Git commands ─────────────────────────────────────────────────────


@_git_app.command("post-checkout")
def _git_post_checkout(
    prev_head: str = typer.Argument("", help="Previous HEAD ref"),
    new_head: str = typer.Argument("", help="New HEAD ref"),
    branch_flag: str = typer.Argument("", help="1=branch checkout, 0=file"),
) -> None:
    """post-checkout — write plan hint from branch name."""
    del prev_head, new_head  # git passes them; only the branch flag matters
    if _is_biff_enabled():
        handle_post_checkout(branch_flag)


@_git_app.command("post-commit")
def _git_post_commit() -> None:
    """post-commit — write plan hint with commit subject."""
    if _is_biff_enabled():
        handle_post_commit()


@_git_app.command("pre-push")
def _git_pre_push(
    remote: str = typer.Argument("", help="Remote name"),
) -> None:
    """pre-push — suggest /wall for default branch pushes."""
    del remote  # git passes it; the refs come from stdin
    if _is_biff_enabled():
        handle_pre_push(read_pre_push_refs())
