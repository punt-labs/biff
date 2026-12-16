"""Connect to this host's biffd, starting it first when it is down."""

from __future__ import annotations

import asyncio
import logging
import threading
from concurrent.futures import Future
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.client.connection_port import DaemonConnection
    from biff.client.dialer_port import Dialer
    from biff.client.identity import ClientIdentity
    from biff.client.nudge import DaemonNudge
    from biff.client.run_dir_port import RunFiles

__all__ = ["HostConnector"]

logger = logging.getLogger(__name__)


@final
class HostConnector:
    """Opens a connection to the biffd of one run directory."""

    __slots__ = ("_dialer", "_nudge", "_run_dir")

    _run_dir: RunFiles
    _dialer: Dialer
    _nudge: Callable[[RunFiles], DaemonNudge]

    def __new__(
        cls,
        run_dir: RunFiles,
        dialer: Dialer,
        nudge: Callable[[RunFiles], DaemonNudge],
    ) -> Self:
        """Connect through the daemon whose files are in *run_dir*.

        *nudge* builds the nudge for a run directory only when biffd is found
        down, so a corrupt port file is reported by the connect that meets it.
        """
        self = super().__new__(cls)
        self._run_dir = run_dir
        self._dialer = dialer
        self._nudge = nudge
        return self

    async def connect(self, identity: ClientIdentity) -> DaemonConnection:
        """Start biffd if it is down, then say hello as *identity*.

        Cancelling the call, a deadline included, returns at once.
        """
        port = await asyncio.wrap_future(self._discover())
        return await self._dialer.connect(
            run_dir=self._run_dir, port=port, identity=identity
        )

    async def connect_running(self, identity: ClientIdentity) -> DaemonConnection:
        """Connect to biffd without asking the service manager to start it."""
        try:
            return await self._dialer.connect(run_dir=self._run_dir, identity=identity)
        except FileNotFoundError as exc:
            raise ConnectionError(str(exc)) from exc

    def _discover(self) -> Future[int]:
        """Find or start biffd on a thread that never holds up the process's exit.

        The service manager can be slow, and a thread cannot be cancelled.  A
        pool thread is joined when the interpreter exits, so a hook past its
        deadline would still wait for it; a daemon thread is simply left behind.
        """
        found: Future[int] = Future()

        def work() -> None:
            if not found.set_running_or_notify_cancel():
                return
            try:
                port = self._nudge(self._run_dir).ensure_running()
            except Exception as exc:
                logger.warning("could not reach or start biffd", exc_info=True)
                found.set_exception(exc)
            else:
                found.set_result(port)

        threading.Thread(target=work, name="biffd-discovery", daemon=True).start()
        return found
