"""Poll interval configuration tool — ``set_poll_interval``.

Lets users record the polling cadence that ``/biff:read`` schedules and
persist it to ``config.local.yaml``.  The server runs no timer for it
(DES-087).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from biff.config import ensure_gitignore_yaml, load_yaml_local, write_yaml_config

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from biff.server.state import ServerState

_INTERVAL_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*(s|m|h)$")
_INVALID = -1.0  # _parse_interval's answer for text that is not an interval


def _parse_interval(value: str) -> float | None:
    """Parse ``{N}s``, ``{N}m`` or ``{N}h`` to seconds; ``n`` (disable) is ``None``."""
    value = value.strip().lower()
    if value == "n":
        return None
    m = _INTERVAL_RE.fullmatch(value)
    if m is None:
        return _INVALID
    amount = float(m.group(1))
    if amount <= 0:
        return _INVALID  # 0s/0m is invalid — use "n" to disable
    return amount * {"s": 1, "m": 60, "h": 3600}[m.group(2)]


_SET_POLL_INTERVAL_DESCRIPTION = (
    "Record the polling cadence the user asked for. Biff's server runs no "
    "timer for it: messages, walls and talk arrive by NATS push or, on the "
    "local relay, by a file watch, whatever this value is, and an explicit "
    "read recomputes the unread count. The cadence is how often /biff:read "
    "schedules its own check. Accepts {N}s, {N}m or {N}h format (e.g. 2s, "
    "5m, 1h), or n (polling off). Mail nudges between turns follow it at "
    "once; the cadence is persisted to config and read after a restart."
)

_DISABLE_RESPONSE = (
    "Polling is off. Biff's server runs no timer either way: messages, "
    "walls and talk still arrive by NATS push or, on the local relay, by "
    "a file watch. Mail nudges stop now."
)


def register(mcp: FastMCP[ServerState], state: ServerState) -> None:
    """Register the poll configuration tool."""

    @mcp.tool(name="set_poll_interval", description=_SET_POLL_INTERVAL_DESCRIPTION)
    async def set_poll_interval(interval: str) -> str:
        """Save the polling cadence for the next server start.

        Args:
            interval: A positive duration such as '2s' or '5m', or 'n' to turn
                polling off. Arrivals do not depend on it: the server is woken
                by NATS push or by the local relay's file watch.

        Returns:
            A confirmation and restart reminder, or an invalid-interval notice.
            Without a repository the response is returned but no file is saved.

        Raises:
            OSError: The local configuration or gitignore cannot be written.
            ToolError: ``config.local.yaml`` cannot be read or is not a mapping;
                it names the file, and the server keeps serving.
        """
        parsed = _parse_interval(interval)
        if parsed == _INVALID:
            return (
                f"Invalid interval: {interval}. "
                "Use {N}s, {N}m or {N}h format (e.g. 2s, 5m, 1h), or n to disable."
            )

        repo_root = state.checkout.repo_root
        if repo_root is not None:
            existing = load_yaml_local(repo_root)
            existing["poll_interval"] = parsed or 0  # never 0.0: that is rejected above
            write_yaml_config(repo_root, existing, local=True)
            # config.local.yaml is per-user; keep it out of git even when a
            # user has not run interactive configuration.
            ensure_gitignore_yaml(repo_root)

        if state.unread_path is not None:  # the nudge hook speaks only while "True"
            state.unread_path.with_suffix(".polling").write_text(
                str(parsed is not None)
            )
        if parsed is None:
            return _DISABLE_RESPONSE

        return (
            f"Poll interval set to {interval} ({parsed}s). "
            "Mail nudges start now; the server reads the cadence after a restart."
        )
