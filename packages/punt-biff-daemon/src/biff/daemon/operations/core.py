"""The state every connection of one daemon shares."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    from biff.daemon.operations.methods import Methods
    from biff.daemon.operations.relays import RelayPool
    from biff.daemon.operations.resolver import SessionResolver
    from biff.daemon.operations.sessions import SessionTable
    from biff.wire.relay_seed import RelaySeed

__all__ = ["DaemonCore"]


@dataclass(frozen=True)
class DaemonCore:
    """The state every connection of one daemon shares."""

    resolver: SessionResolver
    pool: RelayPool
    sessions: SessionTable
    methods: Methods
    seq: Iterator[int]
    poll_interval: float
    attach_timeout: float
    request_timeout: float
    # The relay settings biffd was started with; a hello may not differ from them.
    relay_seed: RelaySeed
