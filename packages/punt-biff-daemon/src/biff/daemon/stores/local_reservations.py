"""Tty name reservations and reclaim hints of a local relay, under its lock."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.stores.local_files import LocalFiles

if TYPE_CHECKING:
    from biff.daemon.stores.local_tty_names import LocalTtyNames

__all__ = ["LocalReservations"]


class LocalReservations(LocalFiles):
    """The names a local relay reserves for sessions, one lockfile each.

    A mixin of the relay: it needs the lockfile store the relay sets, declared
    below.  A change to a reservation runs under the directory lock; a read
    does not.
    """

    __slots__ = ()

    _names: LocalTtyNames

    async def reserve_tty_name(self, user: str, name: str, session_key: str) -> bool:
        """Reserve a TTY name atomically via O_CREAT|O_EXCL lockfile."""
        with self._lock():
            return self._names.reserve(user, name, session_key)

    async def release_tty_name(self, user: str, name: str) -> None:
        """Release a TTY name reservation by removing the lockfile."""
        with self._lock():
            self._names.release(user, name)

    async def release_tty_name_if(self, user: str, name: str, owner: str) -> bool:
        """Release *name* if *owner* holds it, under the relay's file lock."""
        with self._lock():
            return self._names.release_if(user, name, owner)

    async def refresh_tty_reservation(
        self, user: str, name: str, session_key: str
    ) -> None:
        """Refresh the reservation, if *session_key* still owns it."""
        with self._lock():
            self._names.refresh(user, name, session_key)

    async def get_tty_reservation_owner(self, user: str, name: str) -> str | None:
        """Return the session key that holds *name*, or ``None``."""
        return self._names.owner(user, name)

    async def list_reserved_names(self, user: str) -> list[str]:
        """List reserved TTY names for a user via glob on lockfiles."""
        return self._names.reserved(user)

    async def get_session_tty_hint(self, user: str, session_id: str) -> str | None:
        """Return the last tty_name this session_id claimed, or ``None``."""
        return self._names.hint(user, session_id)

    async def set_session_tty_hint(self, user: str, session_id: str, name: str) -> None:
        """Record the tty_name this session_id claimed (overwrites)."""
        self._names.set_hint(user, session_id, name)
