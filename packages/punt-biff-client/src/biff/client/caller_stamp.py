"""Stamp the harness-declared ``_caller`` onto biff's own tool calls."""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from importlib import import_module
from typing import Protocol, cast

from biff.wire.session_routing import ID_RE

_logger = logging.getLogger(__name__)

# Every name Claude Code gives biff's server: plugin, -dev plugin, direct.
BIFF_TOOL_RE = re.compile(r"mcp__(plugin_biff(-dev)?_)?tty__.*")


def main_agent_id(
    environ: Mapping[str, str], *, ancestors: frozenset[int] | None = None
) -> str | None:
    """Return the main-thread agent id, or ``None`` when it cannot be trusted.

    It is ``CLAUDE_PID``, accepted only when that process is a live ancestor
    of this hook.  A recycled pid, or an environment that never carried one,
    is not an identity.  This corroborates a value the harness supplied; it
    never discovers one.
    """
    raw = environ.get("CLAUDE_PID", "")
    if not raw.isdecimal():
        return None
    live = _live_ancestors() if ancestors is None else ancestors
    return raw if int(raw) in live else None


class _Pid(Protocol):
    @property
    def pid(self) -> int: ...


class _ProcessTree(Protocol):
    def parents(self) -> list[_Pid]: ...


class _Psutil(Protocol):
    """The part of psutil that the ancestor check reads."""

    Process: Callable[[], _ProcessTree]


def _live_ancestors() -> frozenset[int]:
    # Loaded on use, not at import: a psutil that cannot load must surface inside
    # the stamp's fail-closed handler, not while the module is imported.
    psutil: _Psutil = cast("_Psutil", import_module("psutil"))
    return frozenset(p.pid for p in psutil.Process().parents())


def _deny(reason: str) -> dict[str, object]:
    _logger.warning("Caller stamping denied: caller identity unavailable")
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _updated(tool_input: dict[str, object]) -> dict[str, object]:
    # No permissionDecision: an "allow" here would bypass the user's rules.
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "updatedInput": tool_input,
        }
    }


def stamp_failure(tool: str, exc: Exception) -> dict[str, object]:
    """Deny a biff tool call whose stamping crashed, naming the cause."""
    return _deny(f"biff stamping hook failed for {tool}: {exc}")


@dataclass(frozen=True, slots=True)
class CallerStamper:
    """Builds the PreToolUse response that declares who is calling.

    ``main_agent_id`` is the corroborated main-thread id, or ``None`` when
    it could not be established.
    """

    main_agent_id: str | None

    def stamp(self, payload: dict[str, object]) -> dict[str, object] | None:
        """Return the hook response for *payload*, or ``None`` to leave it alone."""
        tool = payload.get("tool_name")
        if not isinstance(tool, str):
            return _deny("biff stamping hook could not read the payload: no tool_name")
        if not BIFF_TOOL_RE.fullmatch(tool):
            return None
        args = payload.get("tool_input")
        if not isinstance(args, dict):
            return _deny(
                f"biff stamping hook could not read the payload for {tool}: "
                "tool_input is not an object"
            )
        caller = self._caller(payload)
        if isinstance(caller, str):
            return _deny(
                f"biff stamping hook could not identify the caller of {tool}: {caller}"
            )
        return _updated({**cast("dict[str, object]", args), "_caller": caller})

    def _caller(self, payload: dict[str, object]) -> dict[str, str] | str:
        """Return the ``_caller`` to stamp, or the reason it cannot be known."""
        session_id = payload.get("session_id")
        if not isinstance(session_id, str) or not ID_RE.fullmatch(session_id):
            return f"the payload session_id is missing or malformed ({session_id!r})"
        sub = payload.get("agent_id")
        agent_id = sub if isinstance(sub, str) and sub else self.main_agent_id
        if agent_id is None:
            return (
                "no agent_id in the payload and CLAUDE_PID is not a live ancestor "
                "of the hook"
            )
        if not ID_RE.fullmatch(agent_id):
            return f"the agent_id is malformed ({agent_id!r})"
        return {"session_id": session_id, "agent_id": agent_id}
