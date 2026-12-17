"""The directory of a local relay: its lock, its validated names and its files."""

from __future__ import annotations

import fcntl
from typing import IO, TYPE_CHECKING

from biff.daemon.domain.mailbox_line import parse_mailbox_line
from biff.wire.relay_config import RelayLocation

if TYPE_CHECKING:
    from pathlib import Path

    from biff.wire.models import Message

__all__ = ["LocalFiles"]


class LocalFiles:
    """The shared directory a filesystem relay keeps its mail and sessions in.

    A mixin of the relay: it needs the directory the relay sets, declared
    below.  Every name that becomes part of a path is checked first, so a user
    or a tty cannot escape the directory.
    """

    __slots__ = ()

    _data_dir: Path

    @property
    def data_dir(self) -> Path:
        """The directory this relay keeps its files in."""
        return self._data_dir

    def _lock(self) -> IO[str]:
        """Return the directory's lock file, held (``flock``) until it is closed.

        Every read-modify-write of a mailbox or the sessions file runs under it,
        so another process cannot replace the file with an older snapshot.
        """
        RelayLocation.ensure(self._data_dir)
        lock = (self._data_dir / ".lock").open("a")
        fcntl.flock(lock, fcntl.LOCK_EX)
        return lock

    @staticmethod
    def _validate_user(user: str) -> str:
        """Reject usernames that could escape the data directory."""
        if not user or "/" in user or "\\" in user or ".." in user:
            msg = f"Invalid username: {user!r}"
            raise ValueError(msg)
        return user

    def _validate_session_key(self, session_key: str) -> None:
        """Reject session keys that could escape the data directory."""
        if ":" not in session_key:
            msg = f"Invalid session key (missing ':'): {session_key!r}"
            raise ValueError(msg)
        user, tty = session_key.split(":", maxsplit=1)
        self._validate_user(user)
        if not tty or "/" in tty or "\\" in tty or ".." in tty or ":" in tty:
            msg = f"Invalid tty in session key: {tty!r}"
            raise ValueError(msg)

    def _inbox_path_for_key(self, session_key: str) -> Path:
        """Inbox file path for a session key (``{user}:{tty}``)."""
        self._validate_session_key(session_key)
        safe = session_key.replace(":", "-")
        return self._data_dir / f"inbox-{safe}.jsonl"

    def _user_inbox_path(self, user: str) -> Path:
        """Inbox file path for a user's broadcast mailbox.

        Uses ``userinbox-`` prefix to avoid collision with TTY inbox
        files (``inbox-{user}-{tty}.jsonl``).
        """
        self._validate_user(user)
        return self._data_dir / f"userinbox-{user}.jsonl"

    @staticmethod
    def _lines(path: Path) -> list[str]:
        """Return the lines of *path*, or none if it does not exist."""
        return path.read_text().splitlines() if path.exists() else []

    @staticmethod
    def _read_inbox_file(path: Path) -> list[Message]:
        """Read all messages from an inbox file."""
        lines = LocalFiles._lines(path)
        return [m for m in map(parse_mailbox_line, lines) if m is not None]
