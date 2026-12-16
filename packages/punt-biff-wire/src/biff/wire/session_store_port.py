"""What the session verbs ask of the stored CLI sessions, apart from where they live."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime
    from pathlib import Path

    from biff.wire.session_pointer_port import SessionPointer
    from biff.wire.session_record import CliSessionRecord

__all__ = ["SessionStore"]


class SessionStore(Protocol):
    """A set of stored CLI sessions, one record each.

    The filesystem store satisfies it; the code that picks, hosts and sweeps
    sessions asks only for this, so it never imports the adapter.
    """

    @property
    def root(self) -> Path:
        """Return the directory the records live under."""
        ...

    def current_pointer(self) -> SessionPointer:
        """Return the per-repo pointer that lives beside these records."""
        ...

    def create(self, record: CliSessionRecord) -> None:
        """Persist a new record; refuse an id that exists or is not a CLI id."""
        ...

    def read(self, session_id: str) -> CliSessionRecord:
        """Return the record for *session_id*; ``FileNotFoundError`` when absent."""
        ...

    def list(self) -> tuple[CliSessionRecord, ...]:
        """Return every stored record, ordered by creation time."""
        ...

    def attach(self, session_id: str, *, now: datetime) -> CliSessionRecord:
        """Renew a live lease or revive a dormant session; ended raises."""
        ...

    def rename(self, session_id: str, tty: str) -> CliSessionRecord:
        """Change the session's display name, keeping its id and everything else."""
        ...

    def lapse(self, session_id: str) -> CliSessionRecord:
        """Move a live session to dormant; nothing else is released."""
        ...

    def end(self, session_id: str, *, now: datetime) -> CliSessionRecord:
        """Mark the session ended, stamping ``ended_at`` once."""
        ...

    def expire(self, session_id: str) -> None:
        """Remove a dormant or ended record and its directory."""
        ...

    def expire_plan_markers(self, max_age_seconds: float) -> int:
        """Delete plan-gate files idle for *max_age_seconds*; return how many."""
        ...

    def lifecycle(self, session_id: str) -> AbstractAsyncContextManager[None]:
        """Hold the session's lock across a transition and its side effects."""
        ...
