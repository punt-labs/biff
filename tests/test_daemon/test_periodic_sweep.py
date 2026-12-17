"""The periodic sweep runs its sweeper once on demand and on every interval."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

from biff.daemon.operations.periodic_sweep import PeriodicSweep
from biff.daemon.operations.session_registrar import SessionRegistrar
from biff.daemon.stores.harness_records import HarnessRecords
from biff.wire.session_store import CliSessionStore

if TYPE_CHECKING:
    from pathlib import Path

    from biff.daemon.operations.relays import RelayPool
    from biff.daemon.operations.resolver import SessionResolver


def _sweep(tmp_path: Path, interval: float) -> PeriodicSweep:
    live = SessionRegistrar.table(
        heartbeat_interval=1.0,
        org_refresh_interval=1.0,
        records=HarnessRecords(tmp_path / "harness-sessions"),
    )
    # An empty store: no record is judged, so neither the resolver nor the pool
    # is reached.
    return PeriodicSweep(
        CliSessionStore(tmp_path / "sessions"),
        cast("SessionResolver", object()),
        cast("RelayPool", object()),
        live,
        interval,
    )


async def test_a_sweep_on_demand_completes_one_sweep(tmp_path: Path) -> None:
    sweep = _sweep(tmp_path, 60.0)
    await sweep.sweep()
    assert sweep._sweeper.completed == 1


async def test_a_started_sweep_repeats_until_stopped(tmp_path: Path) -> None:
    sweep = _sweep(tmp_path, 0.01)
    sweep.start()
    deadline = asyncio.get_running_loop().time() + 5
    while sweep._sweeper.completed < 3:
        assert asyncio.get_running_loop().time() < deadline, "never swept again"
        await asyncio.sleep(0.01)
    await sweep.stop()
    await asyncio.sleep(0.05)
    settled = sweep._sweeper.completed
    await asyncio.sleep(0.05)
    assert sweep._sweeper.completed == settled
