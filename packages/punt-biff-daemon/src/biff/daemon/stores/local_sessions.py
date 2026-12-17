"""Presence rows of a local relay: the shared sessions file."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from pydantic import ValidationError

from biff.daemon.domain.relay_port import SESSION_TTL_SECONDS
from biff.daemon.stores.local_files import LocalFiles
from biff.wire.atomic_file import AtomicFile
from biff.wire.models import SessionEvent, UserSession
from biff.wire.relay_config import RelayLocation
from biff.wire.tty import build_session_key

if TYPE_CHECKING:
    from biff.daemon.domain.session_edit import RowChange, SessionEdit

__all__ = ["LocalSessions"]

# The log lines carry the local relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.relay")


class LocalSessions(LocalFiles):
    """The sessions a local relay keeps in ``sessions.json``, keyed ``user:tty``.

    A mixin of the relay.  Every read-modify-write runs under the directory
    lock, and every write is a rewrite by rename.  One directory is one repo and
    keeps no history of sessions that ended.
    """

    __slots__ = ()

    # Session keys for which heartbeat() has already logged a missing-
    # session warning -- caps the warning at once per key rather than
    # once per heartbeat tick, which runs on a fixed interval forever.
    _heartbeat_missing_warned: set[str]

    async def update_session(self, session: UserSession) -> None:
        """Create or update a session (keyed by ``{user}:{tty}``)."""
        self._validate_user(session.user)
        key = build_session_key(session.user, session.tty)
        self._validate_session_key(key)
        with self._lock():
            sessions = self._read_sessions()
            sessions[key] = session
            self._write_sessions(sessions)

    def _is_expired(self, session: UserSession) -> bool:
        """Check if a session has exceeded the idle TTL."""
        age = (datetime.now(UTC) - session.last_active).total_seconds()
        return age > SESSION_TTL_SECONDS

    async def get_session(self, session_key: str) -> UserSession | None:
        """Get a specific session by its ``{user}:{tty}`` key."""
        session = self._read_sessions().get(session_key)
        if session is not None and self._is_expired(session):
            return None
        return session

    async def heartbeat(self, session_key: str, at: datetime | None = None) -> None:
        """Update ``last_active`` for an existing session; skip if missing.

        Matches :meth:`NatsRelay.heartbeat`: a missing session (expired,
        deleted, or not yet created) is skipped rather than replaced with
        a bare ``UserSession(user, tty)``, which would destroy
        ``tty_name``, ``repo``, ``pwd``, ``hostname``, ``plan``, and every
        other field that only the lifespan or a tool handler knows how
        to set.

        Deliberately touches only ``last_active`` (liveness) — never
        ``last_tool_at``, the idle time ``/who``/``/finger`` display.
        ``model_copy(update=...)`` below only overwrites the keys named
        in its ``update`` mapping, so ``last_tool_at`` on the existing
        session survives unchanged.
        """
        if self._edit_row(session_key, lambda row: row.beat(at)) is None:
            # A session vanishing under a running heartbeat loop is
            # anomalous (expired, deleted, or never created) -- warn once
            # per key, not on every tick, since the loop runs on a fixed
            # interval for the lifetime of the process.
            if session_key not in self._heartbeat_missing_warned:
                self._heartbeat_missing_warned.add(session_key)
                logger.warning("Heartbeat found no session; skipping")
        else:
            self._heartbeat_missing_warned.discard(session_key)

    async def update_session_if(self, edit: SessionEdit) -> UserSession | None:
        """Store ``edit.change(row)`` under the relay's file lock."""
        return self._edit_row(edit.key, edit.change)

    def _edit_row(self, key: str, change: RowChange) -> UserSession | None:
        self._validate_session_key(key)
        with self._lock():
            sessions = self._read_sessions()
            existing = sessions.get(key)
            if existing is None:
                return None
            updated = change(existing)
            if updated is not existing:
                sessions[key] = updated
                self._write_sessions(sessions)
            return updated

    async def get_sessions(self) -> list[UserSession]:
        """Get all sessions, filtering expired."""
        return [s for s in self._read_sessions().values() if not self._is_expired(s)]

    async def delete_session(self, session_key: str) -> None:
        """Remove a session from storage, under the directory lock.

        The read-modify-write of ``sessions.json`` must not interleave with
        another process's :meth:`update_session`, or the later rename loses its
        update.  A corrupt file holds no session to remove, so it is reported
        and left as it is.
        """
        self._validate_session_key(session_key)
        with self._lock():
            sessions = self._read_sessions()
            if session_key in sessions:
                del sessions[session_key]
                self._write_sessions(sessions)

    def _read_sessions(self) -> dict[str, UserSession]:
        """Read all sessions; a corrupt file reads as empty and is logged.

        Reading writes nothing: the file stays as it is until a caller's own
        write replaces it.
        """
        path = self._data_dir / "sessions.json"
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text())
            return {k: UserSession.model_validate(v) for k, v in data.items()}
        except (ValidationError, ValueError, json.JSONDecodeError, AttributeError):
            logger.warning(
                "Corrupt sessions file %s; reading it as no sessions "
                "(a later write replaces it)",
                path,
                exc_info=True,
            )
            return {}

    def _write_sessions(self, sessions: dict[str, UserSession]) -> None:
        """Atomically rewrite the sessions file."""
        data = {k: v.model_dump(mode="json") for k, v in sessions.items()}
        RelayLocation.ensure(self._data_dir)
        path = self._data_dir / "sessions.json"
        AtomicFile(path).write(json.dumps(data, indent=2) + "\n")
        path.chmod(0o600)

    async def get_sessions_for_repos(self, repos: frozenset[str]) -> list[UserSession]:
        """Return the sessions of the one repo a local relay serves."""
        del repos  # the interface's; one directory is one repo
        return await self.get_sessions()

    async def append_wtmp(self, event: SessionEvent) -> None:
        """Do nothing: a local relay does not persist session history."""
        del event  # the interface's; there is no history to append to

    async def get_wtmp(
        self, *, user: str | None = None, count: int = 25
    ) -> list[SessionEvent]:
        """Return no events: a local relay does not persist session history."""
        del user, count  # the interface's; there is no history to filter
        return []

    async def last_session_repo(self, address: str) -> str | None:
        """Return no repo: a local relay does not persist session history."""
        del address  # the interface's; there is no history to search
        return None
