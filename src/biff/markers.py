"""Workflow marker files bridging async relay state to sync hooks.

MCP tools (plan, wall) store state in the relay (NATS KV or local JSON),
which requires async access.  Hooks run synchronously.  Marker files
bridge this gap: MCP tools write markers as side effects, hooks check
``is_file()`` or ``read_text()`` in <1ms.

Markers are scoped per-repo via SHA-256 hash of the repo-common-root
(the main checkout's path, shared by every linked worktree -- see
``_stdlib.get_repo_common_root``), matching the existing hint-file
architecture (DES-017).  The plan marker is keyed differently: an
identified session's plan-active file lives at
``~/.punt-labs/biff/plans/{identity}`` with no repo in the key, because the
writer (the MCP server, resolving its own cwd) and the reader (the
``PreToolUse`` gate, resolving the payload cwd) can disagree about the repo.
Two concurrent sessions each get their own file, so one session's
``SessionStart`` cannot clear a sibling session's marker out from under
it, and the gate reads the *caller's own* plan rather than whichever
session happened to write last.  Only the identity-less shared bucket stays
repo-scoped.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Self, cast, final

from biff._stdlib import biff_data_dir

logger = logging.getLogger(__name__)


# Claude session_id / agent_id tokens are hex-and-dash UUIDs; this charset
# is deliberately generous (also admits derived hex routing ids) while
# still refusing anything that could traverse a path (`/`, `..`, etc.).
# An identity that doesn't match owns no marker: reads see nothing, clears
# do nothing, writes raise.  It never degrades to the shared bucket, which
# would let untrusted hook-payload data read or delete a headless plan.
_SAFE_IDENTITY_RE = re.compile(r"^[0-9a-zA-Z_-]{1,128}$")

_SHARED_IDENTITY = "shared"


def hint_dir(worktree_root: str) -> Path:
    """Repo-scoped hint directory: ``~/.punt-labs/biff/hints/{hash}/``.

    An empty *worktree_root* falls back to the shared ``default`` bucket
    and logs a warning: every unresolved repo lands in the same hash, so
    two concurrent repos with unresolvable roots would share plan/wall
    markers.  Fail-open is deliberate (DES-054 amendment "root-resolution
    failure -- fail-open with observability") -- raising here would break
    every read-only caller (``PlanGate.has``, ``read_wall_marker``) --
    but the warning names the cross-contamination consequence so an
    operator can trace a misrouted marker back to its cause.
    """
    if not worktree_root:
        logger.warning(
            "empty worktree_root; hint markers routed to shared 'default' bucket "
            "(cross-repo contamination risk until git root resolves)",
        )
        return biff_data_dir() / "hints" / "default"
    h = hashlib.sha256(worktree_root.encode()).hexdigest()[:16]
    return biff_data_dir() / "hints" / h


def _plan_marker_path(worktree_root: str, identity: str | None) -> Path | None:
    """Path to one session identity's plan-active marker.

    An identified caller's marker is keyed by identity alone, with no repo
    dimension: session and agent ids are UUIDs, unique across repos, and the
    writer (the MCP server, whose cwd is wherever the session began) cannot
    know which repo the reader (the edit gate, resolving the payload cwd)
    will see.  Only the identity-less shared bucket -- headless/CI/SDK
    callers, which pass ``None`` -- needs the repo to keep two repos'
    unscoped plans apart.

    An identity outside the safe charset owns no marker: returning the shared
    bucket for it would let an untrusted id read or clear a headless plan.
    """
    if identity is None:
        return hint_dir(worktree_root) / "plan" / _SHARED_IDENTITY
    if _SAFE_IDENTITY_RE.fullmatch(identity):
        return biff_data_dir() / "plans" / identity
    logger.warning("refusing plan marker for unsafe identity %r", identity)
    return None


def _legacy_plan_marker_paths(identities: tuple[str | None, ...]) -> tuple[Path, ...]:
    """Return the repo-keyed plan files an older biff MCP server wrote for *identities*.

    Diagnostic only: the gate never accepts these as a plan.  An MCP server
    started before the identity-keyed layout keeps writing them, under the repo
    where that server process started -- which need not be the checkout an edit
    names (a workspace parent, say).  So every repo bucket is searched, not just
    *worktree_root*'s.  Finding one tells the user why ``/plan`` appears not to
    work.
    """
    buckets = biff_data_dir() / "hints"
    return tuple(
        path
        for identity in identities
        if identity is not None and _SAFE_IDENTITY_RE.fullmatch(identity)
        for path in sorted(buckets.glob(f"*/plan/{identity}"))
        if path.is_file()
    )


def write_plan_marker(worktree_root: str, identity: str | None, plan_text: str) -> None:
    """Write plan-active marker for PreToolUse gate, atomically.

    The text goes to a temp file beside the marker and is renamed into place,
    so a failed write never leaves a truncated marker or loses the old one.

    Raises:
        ValueError: *identity* is unsafe.
        OSError: the marker cannot be written.
    """
    path = _plan_marker_path(worktree_root, identity)
    if path is None:
        msg = f"cannot write a plan marker for unsafe identity {identity!r}"
        raise ValueError(msg)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(plan_text, encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        msg = (
            f"cannot write the plan marker {path}: {exc}; "
            "the edit gate will deny edits until it can be written"
        )
        raise OSError(msg) from exc


def has_plan_marker(worktree_root: str, identity: str | None) -> bool:
    """Check whether *identity*'s plan-active marker exists."""
    path = _plan_marker_path(worktree_root, identity)
    return path is not None and path.is_file()


def clear_plan_marker(worktree_root: str, identity: str | None) -> None:
    """Remove *identity*'s plan-active marker (plan cleared or session start).

    Removes only this one identity's file -- a concurrent sibling
    session's own marker, keyed under its own identity, is untouched.  An
    unsafe identity owns no marker, so nothing is removed.
    """
    path = _plan_marker_path(worktree_root, identity)
    if path is not None:
        path.unlink(missing_ok=True)


def _touch_plan_marker(worktree_root: str, identity: str | None) -> None:
    """Mark *identity*'s plan as in use, so retention does not age it out.

    A missing marker is left missing, and a failure to renew is logged, not
    raised: it must never be what blocks an edit the marker allows.
    """
    path = _plan_marker_path(worktree_root, identity)
    if path is None:
        return
    try:
        os.utime(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        logger.warning("cannot renew plan marker %s: %s", path, exc)


def read_plan_marker(worktree_root: str, identity: str | None) -> str | None:
    """Read *identity*'s plan-active marker text, or ``None`` if absent."""
    path = _plan_marker_path(worktree_root, identity)
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        # Absent, so the gate denies; the warning is the only trace of why.
        logger.warning("cannot read plan marker %s: %s", path, exc)
        return None
    return text or None


@final
class PlanGate:
    """One caller's plan markers: the identities it owns and the repo it edits in.

    An identified caller's marker is keyed by identity alone, so *root* matters
    only to the identity-less shared bucket (``None`` among the identities).
    """

    __slots__ = ("_identities", "_root")

    _root: str
    _identities: tuple[str | None, ...]

    def __new__(cls, root: str, identities: tuple[str | None, ...]) -> Self:
        """Gate the caller owning *identities*, editing in the repo at *root*."""
        self = super().__new__(cls)
        self._root = root
        self._identities = identities
        return self

    @classmethod
    def for_payload(cls, root: str, data: Mapping[str, object]) -> Self:
        """Return the gate for the hook payload *data*, editing in the repo at *root*.

        The gate's *write* path is scoped to a single identity, so a
        ``SessionStart`` can never wipe a sibling's marker.  The *read* path
        walks a preference list of *this caller's own* identities:

        1. ``agent_id`` -- a dispatched in-process subagent's own id, delivered
           on its tool-call payloads.
        2. ``session_id`` -- the top-level session.  A subagent whose
           ``Bash``-invoked ``biff plan`` wrote under the leader's
           ``session_id`` (no channel today for a subagent's ``Bash`` to learn
           its own ``agent_id``) would, on an ``agent_id``-only read, find no
           marker and strand every edit.
        3. ``None`` (the shared bucket) -- only when the payload carries no
           identity at all, so headless/CI/SDK writes remain visible.  An
           identified caller never reads it: the shared bucket is where an
           unscoped CLI ``biff plan`` writes, and it must not authorize a
           session it knows nothing about.
        """
        ids = (data.get(key) for key in ("agent_id", "session_id"))
        identities = tuple(dict.fromkeys(v for v in ids if isinstance(v, str) and v))
        return cls(root, identities or (None,))

    @staticmethod
    def clear(root: str, identity: str | None) -> None:
        """Remove *identity*'s own marker, never a sibling's.

        A marker that cannot be removed must not abort the hook; the warning
        names the file so the leftover plan can be traced.
        """
        try:
            clear_plan_marker(root, identity)
        except OSError as exc:
            logger.warning("cannot clear the plan marker %s: %s", exc.filename, exc)

    @staticmethod
    def has(root: str, identity: str | None) -> bool:
        """Check whether *identity*'s plan-active marker exists."""
        return has_plan_marker(root, identity)

    @property
    def is_identity_less(self) -> bool:
        """Whether the payload carried no session or agent id at all."""
        return None in self._identities

    def has_plan(self) -> bool:
        """Check whether any identity of this caller has a plan marker."""
        return any(self.has(self._root, i) for i in self._identities)

    def renew(self) -> None:
        """Record that the plan is in use, so the retention sweep keeps it."""
        for identity in self._identities:
            _touch_plan_marker(self._root, identity)

    def log_skipped_shared(self) -> None:
        """Say so when a plan exists only in the shared bucket this caller skips.

        The CLI writes the shared bucket when its environment lacks the session
        id the hook payload carries; without this line the resulting denial
        after ``biff plan`` would have no visible cause.
        """
        if self._root and None not in self._identities and self.has(self._root, None):
            logger.info(
                "plan gate: a plan exists in the shared bucket but was skipped for "
                "an identified session; run /plan from this session to set its own"
            )

    def log_legacy(self) -> bool:
        """Warn about, and report, plan files an older biff MCP server wrote.

        A long-lived ``biff mcp`` started before the identity-keyed layout keeps
        writing ``hints/<hash>/plan/<id>``, which the gate no longer reads.  The
        plan is never honoured; naming the file is what lets the denial be
        traced to a stale server.
        """
        paths = _legacy_plan_marker_paths(self._identities)
        for path in paths:
            logger.warning(
                "plan gate: %s was written by an older biff MCP server; "
                "reconnect the MCP server to write the current marker",
                path,
            )
        return bool(paths)


# ── Wall markers ─────────────────────────────────────────────────────


def write_wall_marker(worktree_root: str, text: str, expires_at: datetime) -> None:
    """Write wall-active marker with text and expiry."""
    d = hint_dir(worktree_root)
    d.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"text": text, "expires_at": expires_at.isoformat()},
    )
    (d / "wall-active").write_text(payload)


def clear_wall_marker(worktree_root: str) -> None:
    """Remove wall-active marker."""
    (hint_dir(worktree_root) / "wall-active").unlink(missing_ok=True)


def read_wall_marker(worktree_root: str) -> str | None:
    """Read active wall text, or ``None`` if absent/expired."""
    path = hint_dir(worktree_root) / "wall-active"
    if not path.is_file():
        return None
    try:
        data: object = cast("object", json.loads(path.read_text()))
        if not isinstance(data, dict):
            return None
        d = cast("dict[str, object]", data)
        text = d.get("text")
        expires_str = d.get("expires_at")
        if not isinstance(text, str) or not isinstance(expires_str, str):
            return None
        expires = datetime.fromisoformat(expires_str)
        if expires <= datetime.now(UTC):
            path.unlink(missing_ok=True)
            return None
        return text
    except (json.JSONDecodeError, ValueError, TypeError, OSError):
        return None
