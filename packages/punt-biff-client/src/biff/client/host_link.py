"""Wire the client's host connection to this machine's biffd and service manager."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING, Self, final

from biff.client.connection import DaemonClient
from biff.client.host import HostConnector
from biff.client.nudge import DaemonNudge
from biff.client.starter import HostStarter
from biff.wire.supervision.biffd import BIFFD_SPEC

if TYPE_CHECKING:
    from biff.client.connection_port import DaemonConnection
    from biff.client.identity import ClientIdentity
    from biff.client.run_dir_port import RunFiles
    from biff.wire.supervision.spec import ServiceSpec

__all__ = ["HostLink"]


@final
class _ClientDialer:
    """Opens the real ``DaemonClient`` connection."""

    __slots__ = ()

    async def connect(
        self, *, run_dir: RunFiles, identity: ClientIdentity, port: int | None = None
    ) -> DaemonConnection:
        """Open a connection on *port*, or on the port the daemon recorded."""
        return await DaemonClient.connect(run_dir=run_dir, identity=identity, port=port)


@final
class HostLink:
    """The client's way to this host's biffd: its run files and its service manager."""

    __slots__ = ("_spec",)

    _spec: ServiceSpec

    def __new__(cls, spec: ServiceSpec = BIFFD_SPEC) -> Self:
        """Link to the service *spec* names, biffd by default."""
        self = super().__new__(cls)
        self._spec = spec
        return self

    def nudge(self, run_dir: RunFiles) -> DaemonNudge:
        """Return the nudge that starts biffd through this host's service manager.

        Raises:
            DaemonPortFileError: The port file in *run_dir* does not hold a port.
        """
        return DaemonNudge.for_host(
            run_dir, partial(HostStarter.for_host, self._spec), self._spec
        )

    @classmethod
    def connector(cls, run_dir: RunFiles) -> HostConnector:
        """Return the connector that starts biffd first when it is down."""
        return HostConnector(run_dir, _ClientDialer(), cls().nudge)
