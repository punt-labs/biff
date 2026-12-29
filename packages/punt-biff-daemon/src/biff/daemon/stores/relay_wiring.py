"""Choose the daemon's session resolver, relay pool and kept records for this host."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.credentials_home_resolver import CredentialsHomeResolver
from biff.daemon.operations.relays import RelayPool
from biff.daemon.stores.disk_resolver import DiskResolver
from biff.daemon.stores.harness_records import HarnessRecords
from biff.daemon.stores.relay_select import RelaySelector
from biff.daemon.stores.seed_record import SeedRecord
from biff.daemon.stores.spill_wiring import SpillWiring
from biff.wire.identity import resolve_human_identity

if TYPE_CHECKING:
    from pathlib import Path

    from biff.daemon.operations.relays import RelayFactory
    from biff.daemon.operations.resolver import SessionResolver
    from biff.daemon.operations.spill import Spill
    from biff.wire.relay_seed import RelaySeed

__all__ = ["RelayWiring"]


@final
class RelayWiring:
    """Builds the resolver and relay pool, from the given ones or the host's own.

    A resolver or factory handed in replaces the host's default; the daemon
    tests hand in fakes, a running daemon hands in none.
    """

    __slots__ = ("_factory", "_resolver", "_seed")

    _resolver: SessionResolver | None
    _factory: RelayFactory | None
    _seed: RelaySeed

    def __new__(
        cls,
        resolver: SessionResolver | None,
        factory: RelayFactory | None,
        seed: RelaySeed,
    ) -> Self:
        """Wire *resolver* and *factory* (the host's own when ``None``) to *seed*."""
        self = super().__new__(cls)
        self._resolver = resolver
        self._factory = factory
        self._seed = seed
        return self

    def resolver(self) -> CredentialsHomeResolver:
        """Return the resolver every path that opens a relay resolves through."""
        return CredentialsHomeResolver(self._resolver or DiskResolver(), self._seed)

    @staticmethod
    def identity(user: str, root: Path) -> tuple[str, str, str]:
        """Resolve a bound CLI user against the checkout at allocation time."""
        return resolve_human_identity(user, root)

    def pool(self) -> RelayPool:
        """Return the pool that opens relays with the factory."""
        return RelayPool(self._factory or self.selecting())

    def records(self, path: Path) -> HarnessRecords:
        """Return the harness sessions kept at *path*, as this seed's sessions."""
        return HarnessRecords(path, self._seed)

    def note_seed(self, path: Path) -> str:
        """Record the seed at *path*; say what changed since the last start."""
        return SeedRecord(path).record(self._seed)

    @staticmethod
    def spill(data_dir: Path, run_dir: Path) -> Spill:
        """Return the spill kept in *data_dir*, falling back to *run_dir*."""
        return SpillWiring(data_dir, run_dir).build()

    @staticmethod
    def selecting() -> RelayFactory:
        """Return the factory that builds the relay a session's config selects."""
        return lambda resolved: RelaySelector(
            resolved.config, resolved.data_dir
        ).select()
