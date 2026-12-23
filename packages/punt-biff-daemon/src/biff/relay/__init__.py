"""Local filesystem implementation of the relay protocol.

The protocol is :class:`~biff.daemon.domain.relay_port.Relay`.

Session keys are composite ``{user}:{tty}`` strings.  Each server
instance owns one session key.

``LocalRelay`` implements the relay over a shared filesystem
directory with per-session inbox files, per-user inbox files,
and a shared sessions file::

    {data_dir}/
        userinbox-kai.jsonl        # per-user mailbox (broadcast)
        inbox-kai-a1b2c3d4.jsonl   # per-TTY mailbox (targeted)
        userinbox-eric.jsonl
        inbox-eric-12345678.jsonl
        sessions.json

``NatsRelay`` (in :mod:`biff.nats_relay`) implements the same protocol
over a NATS server for networked deployments.  Callers outside the
adapters depend on :mod:`biff.daemon.domain.relay_port`, never on this module.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from biff.daemon.stores.local_mail import LocalMail
from biff.daemon.stores.local_reservations import LocalReservations
from biff.daemon.stores.local_sessions import LocalSessions
from biff.daemon.stores.local_tty_names import LocalTtyNames
from biff.wire.atomic_file import AtomicFile
from biff.wire.models import WallPost
from biff.wire.unread import as_str_dict

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path

__all__ = ["LocalRelay"]


@dataclass(frozen=True, slots=True)
class _WallFile:
    """One atomic file holds both the post and its revision."""

    path: Path
    lock: Callable[[], AbstractContextManager[object]]

    def replace(self, wall: WallPost | None) -> None:
        """Advance the revision under the directory lock."""
        with self.lock():
            _, revision = self.read()
            self.store(wall, revision + 1)

    def snapshot(self) -> tuple[WallPost | None, int]:
        """Read a single revision, locking only when cleaning up an expired post."""
        try:
            return self._active()
        except OSError:
            # An unavailable wall must not hide mail or Talk arrivals.
            return None, 0

    def _active(self) -> tuple[WallPost | None, int]:
        wall, revision = self.read()
        if wall is None or not wall.is_expired:
            return wall, revision
        return self._expire()

    def _expire(self) -> tuple[WallPost | None, int]:
        with self.lock():
            wall, revision = self.read()
            if wall is not None and wall.is_expired:
                self.store(None, revision)
                return None, revision
            return wall, revision

    def store(self, wall: WallPost | None, revision: int) -> None:
        """Keep the counter, not the contents, across clear and expiry."""
        data = {} if wall is None else wall.model_dump(mode="json")
        data["revision"] = revision
        AtomicFile(self.path).write(json.dumps(data) + "\n")
        self.path.chmod(0o600)

    def read(self) -> tuple[WallPost | None, int]:
        """Treat a post from before revision tracking as the first post."""
        try:
            data = as_str_dict(json.loads(self.path.read_bytes()))
            revision = _revision(data.pop("revision", 1))
            return (WallPost.model_validate(data) if data else None), revision
        except (FileNotFoundError, ValueError):
            return None, 0


def _revision(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError("invalid wall revision")
    return value


class LocalRelay(LocalMail, LocalSessions, LocalReservations):
    """Filesystem-backed relay with per-user and per-session inbox files.

    Each concern of the :class:`~biff.daemon.domain.relay_port.Relay` protocol
    is a mixin in ``biff.daemon.stores``: mail, session rows and tty names.
    This class holds the state they share and answers for the concerns a single
    local directory keeps one way: the team wall.
    """

    _wall: _WallFile

    def __new__(cls, data_dir: Path) -> Self:
        """Create a relay that keeps its files under *data_dir*."""
        self = super().__new__(cls)
        self._data_dir = data_dir
        self._wall = _WallFile(data_dir / "wall.json", self._lock)
        self._names = LocalTtyNames(data_dir, self._validate_user)
        self._heartbeat_missing_warned = set()
        return self

    async def set_wall(self, wall: WallPost | None) -> None:
        """Set or clear the team wall broadcast."""
        self._wall.replace(wall)

    async def get_wall(self, *, repo: str | None = None) -> WallPost | None:
        """Read the active wall, returning ``None`` if absent or expired."""
        del repo
        wall, _ = self._wall.snapshot()
        return wall

    async def wall_snapshot(
        self, *, repo: str | None = None
    ) -> tuple[WallPost | None, int]:
        """Read the post and revision without expiring a concurrent replacement."""
        del repo  # the interface's; one directory holds one wall
        return self._wall.snapshot()

    async def close(self) -> None:
        """No-op — filesystem relay has no connection to close."""
