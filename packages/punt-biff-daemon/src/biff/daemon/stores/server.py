"""The per-user Biff service and its loopback listener."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import time
from dataclasses import dataclass
from importlib.metadata import version as pkg_version
from itertools import count
from typing import TYPE_CHECKING, Self, final

from starlette.responses import JSONResponse

from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.core import DaemonCore
from biff.daemon.operations.handback import Handback
from biff.daemon.operations.methods import Methods
from biff.daemon.operations.periodic_sweep import PeriodicSweep
from biff.daemon.operations.session_registrar import SessionRegistrar
from biff.daemon.operations.session_restore import SessionRestore
from biff.daemon.rest.listener import Listener
from biff.daemon.stores.relay_wiring import RelayWiring
from biff.wire.relay_seed import NO_RELAY_SETTINGS, RelaySeed

if TYPE_CHECKING:
    from starlette.requests import Request

    from biff.daemon.operations.relays import RelayFactory
    from biff.daemon.operations.resolver import SessionResolver
    from biff.daemon.operations.sessions import SessionStatus
    from biff.daemon.operations.spill import Spill
    from biff.daemon.rest.listener import Extensions
    from biff.wire.run_dir import RunDir
    from biff.wire.session_store import CliSessionStore

__all__ = ["BiffDaemon", "DaemonStatus"]

logger = logging.getLogger(__name__)

_LOOPBACK = "127.0.0.1"
HEARTBEAT_SECONDS = 60.0
POLL_SECONDS = 1.0
ATTACH_SECONDS = 10.0
REQUEST_SECONDS = 30.0
ORG_REFRESH_SECONDS = 600.0
SESSION_SWEEP_SECONDS = 600.0


@dataclass(frozen=True)
class DaemonStatus:
    """What the daemon holds: relay connections and attached sessions."""

    relay_connections: int
    sessions: tuple[SessionStatus, ...]
    spilled: int
    undeliverable: int
    set_aside: int


@final
class BiffDaemon:
    """One per-user daemon: owns the listener, the relays and the sessions."""

    @dataclass(frozen=True, slots=True)
    class Relays:
        """Where the daemon's relays and session resolution come from.

        The resolver and relay factory default to the repository configuration on
        disk and the relay it selects; tests inject their own.  *relay_seed* names
        the ``BIFF_RELAY_*`` settings the daemon was started with, which sessions
        resolve from and clients may not differ from; ``biffd`` passes those of its
        environment.
        """

        resolver: SessionResolver | None = None
        relay_factory: RelayFactory | None = None
        relay_seed: RelaySeed = NO_RELAY_SETTINGS

    @dataclass(frozen=True, slots=True)
    class Timings:
        """The intervals and timeouts, in seconds, and the read budget, in bytes."""

        heartbeat_interval: float = HEARTBEAT_SECONDS
        poll_interval: float = POLL_SECONDS
        attach_timeout: float = ATTACH_SECONDS
        request_timeout: float = REQUEST_SECONDS
        read_budget: int | None = None  # None: the read method's own default
        org_refresh_interval: float = ORG_REFRESH_SECONDS
        session_sweep_interval: float = SESSION_SWEEP_SECONDS

        def pace(self) -> SessionRegistrar.Pace:
            """Select the two intervals used by live sessions."""
            return SessionRegistrar.Pace(
                heartbeat=self.heartbeat_interval, org_refresh=self.org_refresh_interval
            )

    __slots__ = (
        "_core",
        "_port",
        "_restore",
        "_run_dir",
        "_seed_note",
        "_server",
        "_spill",
        "_spill_task",
        "_started",
        "_sweeper",
        "_wiring",
    )

    _run_dir: RunDir
    _port: int
    _core: DaemonCore
    _restore: SessionRestore
    _spill: Spill
    _spill_task: asyncio.Task[None] | None
    _seed_note: str
    _server: Listener | None
    _started: float
    _sweeper: PeriodicSweep
    _wiring: RelayWiring

    def __new__(
        cls,
        *,
        run_dir: RunDir,
        port: int,
        sessions: CliSessionStore,
        relays: Relays = Relays(),
        timings: Timings = Timings(),
    ) -> Self:
        """Create a daemon that will listen on *port* (0 picks a free one).

        *sessions* holds the CLI session records the daemon owns; it sweeps them
        once at start and every ``timings.session_sweep_interval`` seconds after.

        *relays* says where relays and sessions come from; *timings* sets the
        intervals, timeouts and read budget the daemon runs with.
        """
        self = super().__new__(cls)
        self._run_dir = run_dir
        self._port = port
        wiring = RelayWiring(relays.resolver, relays.relay_factory, relays.relay_seed)
        self._wiring = wiring
        resolver = wiring.resolver()
        pool = wiring.pool()
        records = wiring.records(sessions.root.parent / "harness-sessions")
        spill = wiring.spill(sessions.root.parent, run_dir.path)
        live = SessionRegistrar.table(timings.pace(), records)
        self._core = DaemonCore(
            resolver=resolver,
            pool=pool,
            sessions=live,
            methods=Methods(
                sessions,
                live,
                timings.read_budget,
                annotate_status=spill.annotate,
                lookup=wiring.identity,
            ),
            seq=count(1),
            poll_interval=timings.poll_interval,
            attach_timeout=timings.attach_timeout,
            request_timeout=timings.request_timeout,
            relay_seed=relays.relay_seed,
        )
        self._restore = SessionRestore(records, self._core)
        self._spill = spill
        self._spill_task = None
        self._seed_note = ""
        self._server = None
        self._started = 0.0
        self._sweeper = PeriodicSweep(
            sessions, resolver, pool, live, timings.session_sweep_interval
        )
        return self

    @property
    def port(self) -> int:
        """The bound port; the requested one until :meth:`start` has run."""
        return self._port

    def status(self) -> DaemonStatus:
        """Return the relay connections and sessions the daemon holds."""
        return DaemonStatus(
            relay_connections=self._core.pool.connection_count,
            sessions=self._core.sessions.statuses,
            spilled=self._spill.pending(),
            undeliverable=self._spill.undeliverable(),
            set_aside=self._spill.set_aside(),
        )

    async def start(self, extensions: Extensions | None = None) -> None:
        """Create the token, bind the loopback listener and record its port."""
        try:
            await self._listen(extensions)
        except BaseException:
            # A start that fails leaves nothing running: stop() is not called.
            await self._abort_listen()
            raise
        # Filing mail the last stop could not file waits on relays, so it follows
        # the listener: the installer's /health wait never depends on it.
        self._spill_task = spawn_supervised(self._refile_spill(), "spill retry")

    async def _refile_spill(self) -> None:
        """File the spill back, then keep trying for as long as the daemon runs."""
        await self._spill.resume(self._core)
        await self._spill.keep_filing(self._core)

    async def _abort_listen(self) -> None:
        """Undo a failed start: stop the restore, close the listener, drop the port."""
        await self._restore.stop()
        server, self._server = self._server, None
        if server is not None:
            server.close()
            await self._wait_closed(server)
        self._run_dir.remove_port(owned_by=self._port)

    async def _listen(self, extensions: Extensions | None) -> None:
        """Bind the listener and record its port, then restore the kept sessions.

        Restoring opens every kept session, several at a time, and can take longer
        than the installer waits for ``/health``, so the listener answers first.
        """
        await self._restore.claim()
        listener = Listener(self._core, self._run_dir.ensure_token(), extensions)
        self._seed_note = self._wiring.note_seed(self._run_dir.path / "relay-seed")
        if self._seed_note:
            logger.warning("biffd %s", self._seed_note)
        self._port = await listener.start(self._port, self._health)
        self._server = listener
        self._started = time.monotonic()
        self._run_dir.write_port(self._port)
        self._restore.begin()
        self._sweeper.start()
        logger.info("biffd listening on %s:%d", _LOOPBACK, self._port)

    async def restored(self) -> None:
        """Wait until the kept sessions have been restored, or have failed to be."""
        await self._restore.finished()

    async def stop(self) -> None:
        """Stop listening, close the relays and remove this daemon's port file.

        Each step runs even if an earlier one raised, and the first failure
        still propagates.  The port file is removed only while it still names
        this daemon's port, so a late stop cannot erase its replacement's record.
        """
        await self._restore.stop()
        server, self._server = self._server, None
        await self._sweeper.stop()
        refiling, self._spill_task = self._spill_task, None
        if refiling is not None:
            refiling.cancel()
            await asyncio.gather(refiling, return_exceptions=True)
        try:
            if server is not None:
                server.close()
                await self._wait_closed(server)
        finally:
            try:
                await Handback(self._core, self._spill).close_relays()
            finally:
                self._run_dir.remove_port(owned_by=self._port)

    @staticmethod
    async def _wait_closed(server: Listener) -> None:
        """Wait for the listener's connections to close, for a bounded time.

        A request in flight can hold the listener for its own timeout; the
        hand-back has the mail to give back and the supervisor's deadline to meet.
        """
        try:
            async with asyncio.timeout(Handback.CLOSE_SECONDS):
                await server.wait_closed()
        except TimeoutError:
            logger.warning(
                "the listener did not close within %g s; stopping anyway",
                Handback.CLOSE_SECONDS,
            )

    async def run_foreground(self, extensions: Extensions | None = None) -> None:
        """Serve until SIGINT or SIGTERM, then shut down cleanly.

        A clean stop removes the port file; a crash leaves it, and the next
        start overwrites it.
        """
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._request_stop, sig, stop)
        await self.start(extensions)
        try:
            await stop.wait()
        finally:
            await self.stop()

    @staticmethod
    def _request_stop(sig: signal.Signals, stop: asyncio.Event) -> None:
        """Say which signal asked biffd to stop, then let it shut down."""
        logger.info("biffd stopping: signal=%s pid=%d", sig.name, os.getpid())
        stop.set()

    async def _health(self, _request: Request) -> JSONResponse:
        """Report service health without opening a session."""
        return JSONResponse(
            {
                "version": pkg_version("punt-biff-daemon"),
                "uptime_seconds": round(time.monotonic() - self._started, 3),
                "pid": os.getpid(),
                "relay_seed": self._core.relay_seed.describe(),
                "relay_seed_note": self._seed_note,
            }
        )
