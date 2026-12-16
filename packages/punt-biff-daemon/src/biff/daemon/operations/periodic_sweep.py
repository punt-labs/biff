"""The session sweep, run once at start and again on an interval."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.reconcile_loop import ReconcileLoop
from biff.daemon.operations.session_sweep import SessionSweeper

if TYPE_CHECKING:
    from biff.daemon.operations.relays import RelayPool
    from biff.daemon.operations.resolver import SessionResolver
    from biff.daemon.operations.sessions import SessionTable
    from biff.wire.session_store_port import SessionStore

__all__ = ["PeriodicSweep"]


@final
class PeriodicSweep:
    """Sweeps the stored sessions now, and every interval until stopped."""

    __slots__ = ("_loop", "_sweeper")

    _sweeper: SessionSweeper
    _loop: ReconcileLoop

    def __new__(
        cls,
        store: SessionStore,
        resolver: SessionResolver,
        pool: RelayPool,
        live: SessionTable,
        interval: float,
    ) -> Self:
        """Sweep *store* every *interval* seconds once started."""
        self = super().__new__(cls)
        self._sweeper = SessionSweeper(store, resolver, pool, live)
        self._loop = ReconcileLoop("session sweep", interval, self._sweeper.sweep)
        return self

    async def sweep(self) -> None:
        """Sweep once, outside the interval; a failure propagates."""
        await self._sweeper.sweep()

    def start(self) -> None:
        """Sweep at once and then every interval, until ``stop``."""
        self._loop.start()

    async def stop(self) -> None:
        """End the periodic sweep."""
        await self._loop.halt()
