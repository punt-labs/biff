"""What the host connector asks of whatever opens a connection to biffd."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from biff.client.connection_port import DaemonConnection
    from biff.client.identity import ClientIdentity
    from biff.client.run_dir_port import RunFiles

__all__ = ["Dialer"]


class Dialer(Protocol):
    """Opens one connection to the biffd of a run directory."""

    async def connect(
        self, *, run_dir: RunFiles, identity: ClientIdentity, port: int | None = None
    ) -> DaemonConnection:
        """Open a connection on *port*, or on the port the daemon recorded."""
        ...
