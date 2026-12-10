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
import pathlib
import re
import select
import subprocess
import sys
from typing import TYPE_CHECKING, cast

import typer

from biff.plugins.claude_code.marker_note import UnreadableMarkerNote
from biff.plugins.claude_code.session_errors import SessionNotEndedError
from biff.unloggable import UnloggableError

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
    from biff._stdlib import find_git_root, is_enabled  # noqa: PLC0415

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
    from biff._stdlib import find_git_root  # noqa: PLC0415

    return (root := find_git_root()) is not None and (root / ".beads").is_dir()


def _is_lux_enabled() -> bool:
    """Check whether lux display mode is enabled (delegates to _stdlib)."""
    from biff._stdlib import is_lux_enabled  # noqa: PLC0415

    return is_lux_enabled()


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
    from biff._stdlib import active_dir  # noqa: PLC0415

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


def _identity_candidates(data: dict[str, object]) -> tuple[str | None, ...]:
    """Return this caller's own identities in gate-read preference order.

    The gate's *write* path is scoped to a single identity — the caller's
    preferred one from :func:`_resolve_identity`, so a ``SessionStart``
    can never wipe a sibling's marker (om9's core invariant). The *read*
    path, in contrast, walks a preference list of *this caller's own*
    identities:

    1. ``agent_id`` — a dispatched in-process subagent's own id, delivered
       on its tool-call payloads.
    2. ``session_id`` — the top-level session. A subagent whose
       ``Bash``-invoked ``biff plan`` wrote under the leader's
       ``session_id`` (no channel today for a subagent's ``Bash`` to learn
       its own ``agent_id``) would, on an ``agent_id``-only read, find no
       marker and strand every edit (DES-054 RISK-2).
    3. ``None`` (the shared bucket) — only when the payload carries no
       identity at all, so headless/CI/SDK writes remain visible.  An
       identified caller never reads it: the shared bucket is where an
       unscoped CLI ``biff plan`` writes, and it must not authorize a
       session it knows nothing about.
    """
    ids = (data.get(key) for key in ("agent_id", "session_id"))
    return tuple(dict.fromkeys(v for v in ids if isinstance(v, str) and v)) or (None,)


def _has_any_plan_marker(root: str, identities: tuple[str | None, ...]) -> bool:
    """Check whether any listed identity has a plan marker.

    *root* matters only to the identity-less shared bucket (``None``); an
    identified caller's marker is keyed by identity alone.
    """
    from biff.markers import has_plan_marker  # noqa: PLC0415

    return any(has_plan_marker(root, identity) for identity in identities)


def _log_skipped_shared_plan(root: str, identities: tuple[str | None, ...]) -> None:
    """Say so when a plan exists only in the shared bucket an identified caller skips.

    The CLI writes the shared bucket when its environment lacks the session id
    the hook payload carries; without this line the resulting denial after
    ``biff plan`` would have no visible cause.
    """
    if root and None not in identities and _has_any_plan_marker(root, (None,)):
        logger.info(
            "plan gate: a plan exists in the shared bucket but was skipped for "
            "an identified session; run /plan from this session to set its own"
        )


def _log_legacy_plan(root: str, identities: tuple[str | None, ...]) -> bool:
    """Warn about, and report, plan files an older biff MCP server wrote.

    A long-lived ``biff mcp`` started before the identity-keyed layout keeps
    writing ``hints/<hash>/plan/<id>``, which the gate no longer reads.  The
    plan is never honoured; naming the file is what lets the denial be
    traced to a stale server.
    """
    from biff.markers import legacy_plan_marker_paths  # noqa: PLC0415

    paths = legacy_plan_marker_paths(root, identities)
    for path in paths:
        logger.warning(
            "plan gate: %s was written by an older biff MCP server; "
            "reconnect the MCP server to write the current marker",
            path,
        )
    return bool(paths)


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

    root = _repo_common_root(data)
    identities = _identity_candidates(data)
    if not root and None in identities:
        logger.warning(
            "plan gate: repo-common-root unresolved; allowing edit rather "
            "than wedging on the shared default bucket"
        )
        return None

    if not _has_any_plan_marker(root, identities):
        _log_skipped_shared_plan(root, identities)
        logger.warning("Plan gate denied edit: no plan for this session")
        if _log_legacy_plan(root, identities):
            return _pre_tool_use_deny(
                "Blocked: a plan was written by an older biff MCP server that "
                "this gate cannot read. Reconnect the biff MCP server (/mcp) "
                "or run `biff plan` from a shell, then retry the edit."
            )
        return _pre_tool_use_deny(
            "Blocked: editing files requires a plan. "
            "Run /plan <what you're working on>, then retry the edit."
        )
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


def _parse_pr_event(
    data: dict[str, object],
) -> tuple[str, str, object] | None:
    """Extract (bare_tool, message, pr_number) from a PR tool call.

    Returns ``None`` if the data doesn't represent a valid PR event.
    """
    tool_name = data.get("tool_name", "")
    if not isinstance(tool_name, str):
        return None
    bare = tool_name.rsplit("__", maxsplit=1)[-1] if "__" in tool_name else tool_name
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    ti = cast("dict[str, object]", tool_input)

    if bare == "create_pull_request":
        title = ti.get("title", "")
        if not isinstance(title, str) or not title:
            return None
        response = _parse_tool_response(data.get("tool_response"))
        pr_num = response.get("number")
        if pr_num is None:
            return None
        return bare, f"Created PR #{pr_num}: {title}", pr_num

    if bare == "merge_pull_request":
        pr_num = ti.get("pullNumber") or ti.get("pull_number")
        if not pr_num:
            return None
        title = ti.get("commit_title", "")
        named = f": {title}" if isinstance(title, str) and title else ""
        return bare, f"Merged PR #{pr_num}{named}", pr_num

    return None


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
    from biff.markers import read_wall_marker  # noqa: PLC0415

    wall_active = read_wall_marker(_repo_common_root(data)) is not None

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


def _get_git_branch() -> str:
    """Return the current git branch name, or empty string on failure."""
    try:
        result = subprocess.run(
            ["git", "branch", "--show-current"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return ""


_BEAD_BRANCH_RE = re.compile(r"\b[a-z]+-[a-z0-9]{2,4}\b")


def _expand_branch_plan(branch: str) -> str:
    """Build a plan string from a branch name.

    If the branch contains a task identifier, resolve
    the title.  Otherwise return the branch name as-is, prefixed
    with ``→`` to indicate automatic provenance.
    """
    from biff._stdlib import expand_bead_id  # noqa: PLC0415
    from biff.models import truncate_plan  # noqa: PLC0415

    m = _BEAD_BRANCH_RE.search(branch)
    return truncate_plan(f"→ {expand_bead_id(m.group()) if m else branch}")


def _repo_common_root(data: dict[str, object] | None = None) -> str:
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

    return _markers_hint_dir(_repo_common_root(data))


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

    branch = _get_git_branch()
    if not branch:
        return None

    hint = "" if branch in ("main", "master") else _expand_branch_plan(branch)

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
    except OSError:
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
    try:
        result = subprocess.run(
            ["git", "log", "-1", "--format=%s"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        pass
    return ""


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


def _read_pre_push_refs() -> list[str]:
    """Read pre-push ref lines from stdin (git provides these)."""
    try:
        raw = sys.stdin.read()
        return raw.strip().splitlines() if raw.strip() else []
    except OSError:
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
    except OSError:
        return None
    return (
        "You just pushed to the default branch. "
        "Consider announcing to the team: "
        '/wall "<summary of what shipped>" 10m'
    )


def _detect_collisions(data: dict[str, object] | None = None) -> list[str]:
    """Find other active sessions in the same repo (main checkout or any worktree).

    Reads ``~/.punt-labs/biff/active/`` files and returns session keys whose
    repo_name matches AND whose worktree_root matches (or is absent,
    which conservatively counts as a collision).  ``worktree_root``
    comparison is a plain string match — the current side is the
    repo-common-root, so two sessions in *different* linked worktrees of
    the same repo are treated as one coordination unit, matching
    ``_hint_dir()``'s scope. A stored row containing the nearest worktree
    toplevel instead of the common root cannot match a linked worktree's
    common-root coordinate.

    Returns an empty list when there is no git root or no active dir.
    """
    from biff._stdlib import (  # noqa: PLC0415
        active_dir,
        find_git_root,
        get_repo_slug,
        sanitize_repo_name,
    )

    repo_root = find_git_root()
    if repo_root is None:
        return []
    current_repo = sanitize_repo_name(get_repo_slug(repo_root) or repo_root.name)
    current_worktree = _repo_common_root(data)

    adir = active_dir()
    if not adir.is_dir():
        return []

    collisions: list[str] = []
    try:
        for f in filter(pathlib.Path.is_file, adir.iterdir()):
            try:
                lines = f.read_text().strip().splitlines()
                if len(lines) < 2:
                    continue
                session_key, repo_name = lines[0], lines[1]
            except OSError:
                continue

            if repo_name != current_repo:
                continue

            # Third line is worktree_root (optional — old format lacks it).
            file_worktree = lines[2] if len(lines) >= 3 else ""

            # Conservative: if either side has no worktree info, assume collision.
            if file_worktree and current_worktree and file_worktree != current_worktree:
                continue

            collisions.append(session_key)
    except OSError:
        return []
    return collisions


def _lifecycle(data: dict[str, object]) -> SessionLifecycle:
    """Return the handler of a session hook payload (lazy: it loads biffd's client)."""
    from biff.plugins.claude_code.session_lifecycle import (  # noqa: PLC0415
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
    from biff.markers import clear_plan_marker, read_wall_marker  # noqa: PLC0415

    data = data or {}
    worktree = _repo_common_root(data)
    identity = _resolve_identity(data)
    try:
        clear_plan_marker(worktree, identity)
    except OSError as exc:
        # A stale marker we cannot remove must not abort session startup; the
        # warning names the file so the leftover plan can be traced.
        logger.warning("cannot clear the plan marker %s: %s", exc.filename, exc)

    parts: list[str] = [
        "Biff session starting.",
        "Call /tty to name this session (auto-assigns ttyN).",
    ]

    branch = _get_git_branch()
    if branch:
        plan_text = _expand_branch_plan(branch)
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

    collisions = _detect_collisions()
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
    from biff.markers import read_plan_marker  # noqa: PLC0415

    data = data or {}
    identity = _resolve_identity(data)
    root = _repo_common_root(data)
    # Only the identity-less shared bucket is repo-scoped; an identified plan is
    # readable whether or not the root resolved.
    if root or identity is not None:
        plan_text = read_plan_marker(root, identity)
        if plan_text:
            return f"Current biff plan: {plan_text}. Check /read for unread messages."
    return "Biff session resumed after compaction. Check /read for unread messages."


def handle_session_end(data: dict[str, object] | None = None) -> int:
    """End the session of the SessionEnd payload through biffd.

    biffd ends the one session the payload names, so a live window of the same
    checkout keeps its row.  When biffd cannot be reached the session's local
    files are removed and its presence row waits for biffd's retention sweep.

    Returns the number of sessions biffd ended.

    Raises:
        SessionNotEndedError: biffd refused the end, or did not confirm it (then
            the outcome is unknown: biffd may have ended the session).
    """
    return _lifecycle(data or {}).end()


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
def cc_post_bash() -> None:
    """PostToolUse Bash — bead claims and git checkout nudges."""
    if not _is_biff_enabled():
        return
    data = _read_hook_input()
    result = handle_post_bash(data) or check_plan_hint(data) or check_wall_hint(data)
    if result is not None:
        _emit(_post_tool_use_context(result))


@_cc_app.command("post-pr")
def cc_post_pr() -> None:
    """PostToolUse GitHub PR — suggest /wall for create/merge."""
    if not _is_biff_enabled():
        return
    data = _read_hook_input()
    result = handle_post_pr(data)
    if result is not None:
        _emit(_post_tool_use_context(result))


def _run_session_start(*, resume: bool) -> None:
    from biff.plugins.claude_code.session_output import SessionOutput  # noqa: PLC0415

    data = _read_hook_input()
    note = _open_session(data)
    context = handle_session_resume() if resume else handle_session_start(data)
    if note:
        context = f"{context} {note}"
    _emit(SessionOutput.warned(_hook_context("SessionStart", context), data))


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
def cc_pre_compact() -> None:
    """PreCompact — inject plan into additionalContext before compaction."""
    if _is_biff_enabled():
        _emit(_hook_context("PreCompact", handle_pre_compact(_read_hook_input())))


# ── Git commands ─────────────────────────────────────────────────────


@_git_app.command("post-checkout")
def git_post_checkout(
    prev_head: str = typer.Argument("", help="Previous HEAD ref"),  # noqa: ARG001
    new_head: str = typer.Argument("", help="New HEAD ref"),  # noqa: ARG001
    branch_flag: str = typer.Argument("", help="1=branch checkout, 0=file"),
) -> None:
    """post-checkout — write plan hint from branch name."""
    if _is_biff_enabled():
        handle_post_checkout(branch_flag)


@_git_app.command("post-commit")
def git_post_commit() -> None:
    """post-commit — write plan hint with commit subject."""
    if _is_biff_enabled():
        handle_post_commit()


@_git_app.command("pre-push")
def git_pre_push(
    remote: str = typer.Argument("", help="Remote name"),  # noqa: ARG001
) -> None:
    """pre-push — suggest /wall for default branch pushes."""
    if _is_biff_enabled():
        handle_pre_push(_read_pre_push_refs())
