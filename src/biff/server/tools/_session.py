"""Shared session helpers for tool implementations, and the row revival they use."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self

from biff.models import UserSession
from biff.server.process_session import PROCESS_SESSION
from biff.tty import claim_tty_name

if TYPE_CHECKING:
    from biff.server.state import ServerState

logger = logging.getLogger(__name__)


async def get_or_create_session(state: ServerState) -> UserSession:
    """Get this server's session, creating one if it doesn't exist.

    Uses ``state.session_key`` (``{user}:{tty}``) to look up the
    session, backfilling display_name, hostname, pwd, and tty_name
    from the server state when creating a fresh session.

    A missing row is rebuilt by :class:`SessionRevival`, which reserves
    its tty name again.
    """
    session = await state.relay.get_session(state.session_key)
    if session is None:
        session = await SessionRevival(state).revive()
    else:
        # Backfill fields that may be missing from pre-DES-030 sessions
        # or from sessions created before display_name was resolved.
        updates: dict[str, object] = {}
        if not session.display_name and state.config.display_name:
            updates["display_name"] = state.config.display_name
        if not session.kind and state.config.kind:
            updates["kind"] = state.config.kind
        if not session.repo:
            updates["repo"] = state.config.repo_name
        if updates:
            session = session.model_copy(update=updates)
            await state.relay.update_session(session)
    return session


async def update_current_session(state: ServerState, **updates: object) -> UserSession:
    """Update this server's session, refreshing both activity timestamps.

    ``last_active`` marks the process alive — the same field the
    background heartbeat refreshes on every tick, regardless of whether
    anything happened.  ``last_tool_at`` marks a REAL tool invocation and
    is the single writer for that field outside of session registration:
    every call site is reached from inside a ``track_activity``-decorated
    tool body (see :mod:`biff.server.dormant_guard`), so a call here
    always corresponds to genuine agent/human activity, never a
    background tick.
    """
    session = await get_or_create_session(state)
    now = datetime.now(UTC)
    updates["last_active"] = now
    updates["last_tool_at"] = now
    updated = session.model_copy(update=updates)
    await state.relay.update_session(updated)
    return updated


class SessionRevival:
    """Rebuilds one server's presence row and re-reserves its tty name.

    Lifespan registration writes the row before any tool call, so a missing row
    means it was removed while the process kept running: a reaper sentinel, NATS
    TTL expiry or a manual delete.  The tty reservation expires with the row, so
    the rebuilt row must reserve its name again, or two sessions can show the
    same ``user:ttyN`` and addressed mail can reach either.
    """

    _state: ServerState

    def __new__(cls, state: ServerState) -> Self:
        """Prepare to revive *state*'s row."""
        self = super().__new__(cls)
        self._state = state
        return self

    async def revive(self) -> UserSession:
        """Write a fresh row for this server and return it.

        The rebuilt row resets plan and biff_enabled, so a revival is logged.
        With no stashed name (startup interrupted), the hex-slice placeholder
        keeps ``tty_name`` non-empty, as ``/who`` requires.
        """
        state = self._state
        stashed = PROCESS_SESSION.tty_name
        if stashed:
            logger.warning(
                "Session reaped mid-run; resurrecting with default "
                "plan/biff_enabled state"
            )
            tty_name = await self._reserve(stashed)
        else:
            logger.warning("No reserved tty_name; startup registration did not finish")
            tty_name = state.tty[:8]
        session = UserSession(
            user=state.config.user,
            tty=state.tty,
            tty_name=tty_name,
            hostname=state.hostname,
            pwd=state.pwd,
            display_name=state.config.display_name,
            kind=state.config.kind,
            repo=state.config.repo_name,
            launched_by=state.config.launched_by,
            owner_git=state.config.owner_git,
        )
        await state.relay.update_session(session)
        return session

    async def _reserve(self, name: str) -> str:
        """Reserve *name* again, or the lowest free name when another took it.

        The stash, talk reply hints and resume hint all move with the name, as
        the ``tty`` tool's rename does, so none advertises another's address.
        """
        state, user, key = self._state, self._state.config.user, self._state.session_key
        try:
            name = await claim_tty_name(state.relay, user, key, preferred=name)
        except ValueError:  # taken while this session's row was gone
            name = await claim_tty_name(state.relay, user, key)
        PROCESS_SESSION.set_tty_name(name)
        state.talk.set_tty_name(name)
        await state.relay.set_session_tty_hint(user, state.tty, name)
        return name
