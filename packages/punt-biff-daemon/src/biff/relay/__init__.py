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

from typing import TYPE_CHECKING, Self

from pydantic import ValidationError

from biff.daemon.stores.local_mail import LocalMail
from biff.daemon.stores.local_reservations import LocalReservations
from biff.daemon.stores.local_sessions import LocalSessions
from biff.daemon.stores.local_tty_names import LocalTtyNames
from biff.wire.atomic_file import AtomicFile
from biff.wire.models import WallPost
from biff.wire.relay_config import RelayLocation

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["LocalRelay"]


class LocalRelay(LocalMail, LocalSessions, LocalReservations):
    """Filesystem-backed relay with per-user and per-session inbox files.

    Each concern of the :class:`~biff.daemon.domain.relay_port.Relay` protocol
    is a mixin in ``biff.daemon.stores``: mail, session rows and tty names.
    This class holds the state they share and answers for the concerns a single
    local directory keeps one way: the team wall.
    """

    def __new__(cls, data_dir: Path) -> Self:
        """Create a relay that keeps its files under *data_dir*."""
        self = super().__new__(cls)
        self._data_dir = data_dir
        self._names = LocalTtyNames(data_dir, self._validate_user)
        self._heartbeat_missing_warned = set()
        return self

    async def set_wall(self, wall: WallPost | None) -> None:
        """Set or clear the team wall broadcast."""
        path = self._data_dir / "wall.json"
        if wall is None:
            path.unlink(missing_ok=True)
        else:
            RelayLocation.ensure(self._data_dir)
            AtomicFile(path).write(wall.model_dump_json() + "\n")
            path.chmod(0o600)

    async def get_wall(self, *, repo: str | None = None) -> WallPost | None:
        """Read the active wall, returning ``None`` if absent or expired."""
        del repo  # the interface's; one directory holds one wall
        path = self._data_dir / "wall.json"
        try:  # a missing file is an OSError too
            wall = WallPost.model_validate_json(path.read_text())
        except (ValidationError, ValueError, OSError):
            return None
        if wall.is_expired:
            path.unlink(missing_ok=True)
            return None
        return wall

    async def close(self) -> None:
        """No-op — filesystem relay has no connection to close."""
