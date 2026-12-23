"""The ``Relay`` protocol: how an MCP server talks to the message relay.

The MCP server is per-user; the relay is shared.  Session keys are
composite ``{user}:{tty}`` strings, and each server instance owns one
session key.

:class:`~biff.relay.LocalRelay` implements the protocol over a shared
filesystem directory, and :class:`~biff.nats_relay.NatsRelay` implements
it over a NATS server for networked deployments.  Callers in the
application layers depend on this module and never on an implementation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence
    from datetime import datetime

    from biff.daemon.domain.session_edit import SessionEdit
    from biff.wire.models import (
        Message,
        SessionEvent,
        UnreadSummary,
        UserSession,
        WallPost,
    )

SESSION_TTL_SECONDS = 259_200  # 3 days — covers weekends; KV storage retention


class RelayMail(Protocol):
    """Per-session and per-user mail.

    Two mailbox types exist per user:

    - **User mailbox**: receives broadcast messages (``/write user``).
      POP semantics — first reader consumes.
    - **TTY mailbox**: receives targeted messages (``/write user:tty``).
      One per session.
    """

    # Whether fetching mail removes it from the relay.  A consuming relay (NATS
    # acks on fetch and a work queue deletes on ack) leaves fetched mail nowhere
    # but the caller's hands, so a caller that may fail to deliver it must hold
    # it.  A relay that does not consume returns the same mail until marked read.
    consumes_on_fetch: bool

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        """Deliver a message to the addressed user or session."""
        ...

    async def fetch(self, session_key: str) -> list[Message]:
        """Return unread messages from the targeted session inbox."""
        ...

    async def mark_read(self, session_key: str, ids: Sequence[uuid.UUID]) -> None:
        """Acknowledge the selected session messages."""
        ...

    async def get_unread_summary(self, session_key: str) -> UnreadSummary:
        """Return the unread count for a session."""
        ...

    async def inbox_high_water(self, session_key: str) -> int:
        """Return a number that rises whenever mail arrives for the session.

        It orders arrivals and is never a count: a read may lower it, and it is
        0 for an inbox that has never held mail.  A mail that arrives later is
        always above every value returned earlier, even when the unread count
        is flat (two read, two arrive).
        """
        ...

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        """Return unread broadcast messages from the shared user inbox."""
        ...

    async def mark_read_user_inbox(self, user: str, ids: Sequence[uuid.UUID]) -> None:
        """Acknowledge the selected broadcast messages."""
        ...


class RelayPresence(Protocol):
    """Session presence rows and their liveness."""

    async def update_session(self, session: UserSession) -> None:
        """Store the current presence record for a session."""
        ...

    async def get_session(self, session_key: str) -> UserSession | None:
        """Return the session record, or None if it is absent."""
        ...

    async def update_session_if(self, edit: SessionEdit) -> UserSession | None:
        """Atomically store ``edit.change(row)``; the row, or None if absent."""
        ...

    async def heartbeat(self, session_key: str, at: datetime | None = None) -> None:
        """Refresh liveness; advance ``last_tool_at`` to *at* if that is newer."""
        ...

    async def get_sessions(self) -> list[UserSession]:
        """Return registered sessions visible to this relay."""
        ...

    async def get_sessions_for_repos(self, repos: frozenset[str]) -> list[UserSession]:
        """Return sessions in the selected repositories."""
        ...

    async def delete_session(self, session_key: str) -> None:
        """Remove a session from presence."""
        ...


class RelaySessionHistory(Protocol):
    """The log of sessions that began and ended."""

    async def append_wtmp(self, event: SessionEvent) -> None:
        """Append a login or logout event to session history."""
        ...

    async def get_wtmp(
        self, *, user: str | None = None, count: int = 25
    ) -> list[SessionEvent]:
        """Return recent session events, optionally filtered by user."""
        ...

    async def last_session_repo(self, address: str) -> str | None:
        """Return the repo of the latest event for session ``user:tty``."""
        ...


class RelayWall(Protocol):
    """The team broadcast wall."""

    async def set_wall(self, wall: WallPost | None) -> None:
        """Store the team wall post, or clear it when given None."""
        ...

    async def get_wall(self, *, repo: str | None = None) -> WallPost | None:
        """Return the active wall post, or None when it is absent."""
        ...

    async def wall_snapshot(
        self, *, repo: str | None = None
    ) -> tuple[WallPost | None, int]:
        """Return the post and its store revision from one read."""
        ...


class RelayTtyNames(Protocol):
    """Reserved tty names and the per-session hint used to reclaim one."""

    async def reserve_tty_name(self, user: str, name: str, session_key: str) -> bool:
        """Claim a name for a session and report whether it succeeded."""
        ...

    async def release_tty_name(self, user: str, name: str) -> None:
        """Release the user's reserved name."""
        ...

    async def release_tty_name_if(self, user: str, name: str, owner: str) -> bool:
        """Release *name* only if *owner* still holds it; say whether it did."""
        ...

    async def refresh_tty_reservation(
        self, user: str, name: str, session_key: str
    ) -> None:
        """Refresh the name reservation held by a session."""
        ...

    async def get_tty_reservation_owner(self, user: str, name: str) -> str | None:
        """Return the owning session key, or None if unreserved."""
        ...

    async def list_reserved_names(self, user: str) -> list[str]:
        """Return the user's reserved session names."""
        ...

    async def get_session_tty_hint(self, user: str, session_id: str) -> str | None:
        """Return the session's last name hint, or None if absent."""
        ...

    async def set_session_tty_hint(self, user: str, session_id: str, name: str) -> None:
        """Store a name hint for a resumed session."""
        ...


class RelayLifecycle(Protocol):
    """The end of a relay's use."""

    async def close(self) -> None:
        """Release the relay's connections and background work."""


class Relay(
    RelayMail,
    RelayPresence,
    RelaySessionHistory,
    RelayWall,
    RelayTtyNames,
    RelayLifecycle,
    Protocol,
):
    """Interface between an MCP server and the message relay.

    Session keys are ``{user}:{tty}`` composite strings.  The relay is the
    union of the concern-sized protocols it inherits, so a caller that needs
    one concern can accept that protocol alone.
    """
