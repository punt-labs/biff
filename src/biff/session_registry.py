"""Session registration helpers: the resumable TTY alias and the active marker."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff._stdlib import active_dir
from biff.tty import claim_tty_name, validate_reclaimable_name

if TYPE_CHECKING:
    from biff.relay_port import Relay

logger = logging.getLogger(__name__)


def write_active_session(
    repo_name: str, session_key: str, worktree_root: str = ""
) -> None:
    """Mark a session as active so SessionEnd hooks can find it.

    Writes ``~/.punt-labs/biff/active/{safe_key}`` containing the session key,
    repo name, and worktree root (one per line).  The SessionEnd hook reads
    these files to find the sessions of the checkout it is closing.  Readers
    accept a file without the third line.
    """
    d = active_dir()
    d.mkdir(parents=True, exist_ok=True)
    safe = session_key.replace(":", "-")
    (d / safe).write_text(f"{session_key}\n{repo_name}\n{worktree_root}\n")


def write_marker(repo_name: str, session_key: str, worktree_root: str) -> None:
    """Write the active-session marker, logging OSError rather than swallowing it.

    A missing marker breaks SessionEnd hook cleanup — failures must be
    visible in logs so operators can diagnose them.
    """
    try:
        write_active_session(repo_name, session_key, worktree_root=worktree_root)
    except OSError as exc:
        logger.warning("Failed to write active marker: %s", type(exc).__name__)


async def claim_resumable_name(
    relay: Relay,
    user: str,
    tty_hex: str,
    session_key: str,
    preferred_name: str | None = None,
) -> str:
    """Claim a TTY name for a session, preferring the alias it last held.

    Raises:
        ValueError: *preferred_name* was requested explicitly and is taken.
    """
    # Resume reclaim: when no name is explicitly requested, prefer
    # the ttyN this session_id last held so a resumed session keeps its alias.
    # The routing token (tty_hex) is the session_id under identity routing.
    from_hint = False
    if preferred_name is None:
        # The reclaim hint value is team-writable and flows into a KV key /
        # NATS subject via claim_tty_name — validate at this trust boundary.
        # A malformed or namespace-colliding value is ignored (fall back to a
        # fresh alias), never fed to claim_tty_name.
        candidate = await relay.get_session_tty_hint(user, tty_hex)
        if candidate is not None and validate_reclaimable_name(candidate) is None:
            preferred_name = candidate
            from_hint = True
        elif candidate is not None:
            logger.warning("ignoring malformed reclaim hint; using a fresh alias")
    try:
        tty_name = await claim_tty_name(
            relay, user, session_key, preferred=preferred_name
        )
        if from_hint:
            logger.info("reclaimed prior alias %s on resume", tty_name)
    except ValueError:
        # The fallback fires ONLY for a name that came from the resume hint
        # (from_hint) — the prior ttyN was taken while this session was gone
        # (edge case 6), so reassign the lowest-free alias.  Routing is
        # unaffected: the inbox keys on the session_id, not the display alias;
        # only the human-facing alias moves.  An explicitly-requested name
        # (from_hint is False) still raises to its caller.
        if not from_hint:
            raise
        tty_name = await claim_tty_name(relay, user, session_key, preferred=None)
        logger.info(
            "prior alias %s taken on resume; reassigned %s",
            preferred_name,
            tty_name,
        )
    return tty_name
