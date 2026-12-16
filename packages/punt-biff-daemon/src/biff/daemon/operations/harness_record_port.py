"""What the daemon's session code asks of the records that keep harness sessions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from contextlib import AbstractContextManager
    from datetime import datetime

    from biff.daemon.domain.session_key import SessionKey
    from biff.daemon.operations.stamp_reader import StampReader
    from biff.wire.frame_client import Hello

__all__ = ["HarnessRecordStore", "KeptSession"]


@dataclass(frozen=True, slots=True)
class KeptSession:
    """A session kept across a restart, and what the daemon knew of it."""

    hello: Hello
    dormant_since: datetime | None
    """When its last connection left; ``None``: one was on it when written."""
    failed_starts: int
    """How many starts in a row could not build it again."""
    relay_seed: str
    """biffd's seed identity when it opened the session (``RelaySeed.identity``)."""


class HarnessRecordStore(Protocol):
    """One record per harness session, enough to build it again at daemon start."""

    def kept_while_opening(
        self, hello: Hello, *, keep: bool
    ) -> AbstractContextManager[None]:
        """Keep *hello*'s record (when *keep*) while its session opens."""
        ...

    def mark(self, key: SessionKey, dormant_since: datetime | None) -> None:
        """Record when the session's last connection left (``None``: one is on it)."""
        ...

    def attached(self, key: SessionKey, run: str) -> None:
        """Record that a connection is on the session, and the run it claims."""
        ...

    def failed(self, key: SessionKey) -> int:
        """Count one more start that could not build the session; return the count."""
        ...

    def remove(self, key: SessionKey) -> None:
        """Forget the session *key* names; a session never kept is fine."""
        ...

    def activity_stamp(self, session_id: str) -> StampReader:
        """Return the stamp the hook of session *session_id* keeps."""
        ...

    def remove_status_files(self, session_id: str) -> None:
        """Remove the files the session's hook left; one that cannot go is logged."""
        ...

    def load(self) -> tuple[KeptSession, ...]:
        """Return every kept session; an unreadable record is skipped."""
        ...
