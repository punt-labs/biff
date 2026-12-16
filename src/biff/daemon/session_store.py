"""Filesystem store for CLI session records and their lifecycle transitions."""

from __future__ import annotations

import logging
import os
import tempfile
import time
from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Self

from biff.daemon.session_lock import SessionLock
from biff.daemon.session_pointer import CurrentPointer
from biff.wire._stdlib import biff_data_dir
from biff.wire.session_record import (
    CLI_ID_HEX_CHARS,
    CLI_ID_PREFIX,
    CLI_ID_RE,
    CliSessionRecord,
)
from biff.wire.session_routing import ID_RE, MAX_ID_LENGTH, SessionIdError

logger = logging.getLogger(__name__)

_RECORD_FILE = "session.json"
_LOCK_DIR = "locks"

type _Step = Callable[[CliSessionRecord], CliSessionRecord]


@dataclass(frozen=True, slots=True)
class CliSessionStore:
    """One JSON record per session under ``root/<session_id>/session.json``."""

    root: Path

    @classmethod
    def default(cls) -> Self:
        """Return the store at ``~/.punt-labs/biff/sessions``."""
        return cls(biff_data_dir() / "sessions")

    def current_pointer(self) -> CurrentPointer:
        """Return the per-repo pointer directory beside the records."""
        return CurrentPointer(self.root.parent / "current")

    def create(self, record: CliSessionRecord) -> None:
        """Persist a new record; refuse an id that exists or is not a CLI id."""
        if not CLI_ID_RE.fullmatch(record.session_id):
            msg = (
                f"session_id must be {CLI_ID_PREFIX!r} plus {CLI_ID_HEX_CHARS} "
                f"hex characters, got {record.session_id!r}"
            )
            raise ValueError(msg)
        path = self._record_path(record.session_id)
        with self._locked(record.session_id):
            if path.exists():
                msg = f"session id already exists: {record.session_id}"
                raise FileExistsError(msg)
            self._write(path, record)

    def read(self, session_id: str) -> CliSessionRecord:
        """Return the record for *session_id*; FileNotFoundError when absent."""
        path = self._record_path(session_id)
        try:
            text = path.read_text()
        except FileNotFoundError:
            msg = f"unknown session: {session_id}"
            raise FileNotFoundError(msg) from None
        record = CliSessionRecord.from_json(text)
        if record.session_id != session_id:
            msg = (
                f"malformed session record: id mismatch, directory "
                f"{session_id!r} holds {record.session_id!r}"
            )
            raise ValueError(msg)
        return record

    def list(self) -> tuple[CliSessionRecord, ...]:
        """Return every stored record, ordered by creation time."""
        if not self.root.is_dir():
            return ()
        records: list[CliSessionRecord] = []
        for d in self.root.iterdir():
            if not CLI_ID_RE.fullmatch(d.name):
                continue
            try:
                records.append(self.read(d.name))
            except FileNotFoundError:
                continue  # expired between the scan and the read
            except ValueError:
                # One unreadable record (corrupt, or written by a newer biff)
                # must not make every command fail.
                logger.warning("skipping unreadable session %s", d.name, exc_info=True)
        return tuple(sorted(records, key=lambda r: r.created_at))

    def attach(self, session_id: str, *, now: datetime) -> CliSessionRecord:
        """Renew a live lease or revive a dormant session; ended raises."""
        return self._apply(session_id, lambda r: r.attached(now))

    def rename(self, session_id: str, tty: str) -> CliSessionRecord:
        """Change the session's display name, keeping its id and everything else."""
        return self._apply(session_id, lambda r: r.renamed(tty))

    def lapse(self, session_id: str) -> CliSessionRecord:
        """Move a live session to dormant; nothing else is released."""
        return self._apply(session_id, lambda r: r.lapsed())

    def end(self, session_id: str, *, now: datetime) -> CliSessionRecord:
        """Mark the session ended, stamping ``ended_at`` once."""
        return self._apply(session_id, lambda r: r.ended(now))

    def expire(self, session_id: str) -> None:
        """Remove a dormant or ended record and its directory."""
        path = self._record_path(session_id)
        self._require_known(session_id)
        with self._locked(session_id):
            if self.read(session_id).state == "live":
                msg = f"cannot expire live session {session_id}"
                raise ValueError(msg)
            path.unlink()
            path.parent.rmdir()

    def expire_plan_markers(self, max_age_seconds: float) -> int:
        """Delete plan-gate files in ``plans/`` idle for *max_age_seconds*.

        A session that dies without a SessionEnd leaves its marker behind and
        no session record owns it, so the age comes from modification time.
        The edit gate renews the marker of a session that is still editing.
        Return how many files were removed.
        """
        cutoff = time.time() - max_age_seconds
        entries = self._plan_files(self.root.parent / "plans")
        return sum(self._expire_plan_file(entry, cutoff) for entry in entries)

    @staticmethod
    def _plan_files(plans: Path) -> tuple[Path, ...]:
        """List *plans*: none when it is absent, and none (logged) when unreadable."""
        try:
            return tuple(plans.iterdir())
        except FileNotFoundError:
            return ()
        except OSError as exc:
            # Housekeeping must never end the sweep task: report and move on.
            logger.warning("cannot list the plan markers in %s: %s", plans, exc)
            return ()

    @staticmethod
    def _expire_plan_file(entry: Path, cutoff: float) -> bool:
        """Delete *entry* when it is a file last touched before *cutoff*."""
        try:
            if not entry.is_file() or entry.stat().st_mtime >= cutoff:
                return False
            entry.unlink()
        except OSError as exc:
            logger.warning("cannot expire plan marker %s: %s", entry, exc)
            return False
        return True

    def _apply(self, session_id: str, step: _Step) -> CliSessionRecord:
        path = self._record_path(session_id)
        self._require_known(session_id)
        # Held across read, compute and write so a concurrent process cannot
        # write back a stale state (e.g. revive a session another just ended).
        with self._locked(session_id):
            updated = step(self.read(session_id))
            self._write(path, updated)
        return updated

    def _require_known(self, session_id: str) -> None:
        # Cheap pre-check so an unknown id never creates a lock file.
        if not (self.root / session_id).is_dir():
            msg = f"unknown session: {session_id}"
            raise FileNotFoundError(msg)

    @property
    def _lock(self) -> SessionLock:
        return SessionLock(self.root / _LOCK_DIR)

    @asynccontextmanager
    async def lifecycle(self, session_id: str) -> AsyncGenerator[None]:
        """Hold the session's lock across a transition AND its relay side effects."""
        self._record_path(session_id)  # validates the id before any path is built
        async with self._lock.hold(session_id):
            yield

    def _locked(self, session_id: str) -> AbstractContextManager[None]:
        return self._lock.hold_blocking(session_id)

    def _record_path(self, session_id: str) -> Path:
        # Validate before building any path so a hostile id cannot escape root.
        if not ID_RE.fullmatch(session_id):
            msg = (
                f"session_id must match [A-Za-z0-9_-]+ and be at most "
                f"{MAX_ID_LENGTH} characters, got {session_id!r}"
            )
            raise SessionIdError(msg)
        return self.root / session_id / _RECORD_FILE

    def _write(self, path: Path, record: CliSessionRecord) -> None:
        directory = path.parent
        directory.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        directory.mkdir(mode=0o700, exist_ok=True)
        directory.chmod(0o700)
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".session-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w") as fh:
                fh.write(record.to_json())
            Path(tmp).chmod(0o600)
            Path(tmp).replace(path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
