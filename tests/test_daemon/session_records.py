"""Fixed times and a record factory shared by the session record and store tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from biff.wire.session_record import CliSessionRecord, SessionOwner

T0 = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=5)
T2 = T0 + timedelta(minutes=10)


def new_record(tty: str = "tty1", now: datetime = T0) -> CliSessionRecord:
    """Return a fresh live record for user ``kai`` in repo ``biff``."""
    return CliSessionRecord.new(
        tty=tty,
        owner=SessionOwner(
            user="kai", repo="biff", repo_root="/work/biff", hostname="host1"
        ),
        now=now,
    )
