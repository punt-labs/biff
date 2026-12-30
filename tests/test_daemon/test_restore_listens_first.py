"""biffd binds its listener and answers /health before it finishes restoring."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.stores.server import BiffDaemon
from biff.wire.supervision.health import HealthProbe
from tests.test_daemon.claude_seats import until
from tests.test_daemon.conftest import FakeResolver

if TYPE_CHECKING:
    from biff.daemon.operations.relays import ResolvedSession
    from biff.wire.frame_client import Hello
    from tests.test_daemon.conftest import Harness

START_DEADLINE = 3.0
"""Seconds a start may take while a restore is held; unfixed code never returns."""


class GatedResolver:
    """Resolves as the harness does, but holds the repositories named *slow*."""

    def __init__(self, base: Path, slow: str) -> None:
        self._inner = FakeResolver(base)
        self._slow = slow
        self.gate = asyncio.Event()
        self.reached = asyncio.Event()

    async def resolve(self, hello: Hello) -> ResolvedSession:
        if Path(hello.cwd).name == self._slow:
            self.reached.set()
            await self.gate.wait()
        return await self._inner.resolve(hello)


async def _keep(harness: Harness, session_id: str, cwd: str) -> None:
    """Connect a session and leave, so the daemon keeps its record."""
    client = await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=harness.daemon.port,
        identity=ClientIdentity(
            client="mcp",
            session_id=session_id,
            main_agent_id="a1",
            cwd=cwd,
            user="kai",
        ),
    )
    await client.close()


async def _start(harness: Harness, resolver: GatedResolver) -> BiffDaemon:
    daemon = BiffDaemon(
        run_dir=harness.run_dir,
        port=0,
        sessions=harness.sessions,
        relays=BiffDaemon.Relays(resolver=resolver, relay_factory=harness.factory),
        timings=BiffDaemon.Timings(
            heartbeat_interval=0.05,
            poll_interval=0.02,
            attach_timeout=30.0,
        ),
    )
    async with asyncio.timeout(START_DEADLINE):
        await daemon.start()
    return daemon


def _restore_tasks() -> list[str]:
    return [
        t.get_name() for t in asyncio.all_tasks() if "session restore" in t.get_name()
    ]


async def test_health_answers_while_the_last_kept_session_is_still_restoring(
    harness: Harness,
) -> None:
    await _keep(harness, "s-fast", "/work/repo")
    await _keep(harness, "s-slow", "/work/slow")
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    resolver = GatedResolver(harness.relays_dir, slow="slow")

    restarted = await _start(harness, resolver)
    try:
        await asyncio.wait_for(resolver.reached.wait(), START_DEADLINE)
        health = await asyncio.to_thread(HealthProbe(restarted.port).fetch, 2.0)
        held_before = {x.session_id for x in restarted.status().sessions}
        resolver.gate.set()
        await until(
            lambda: (
                {x.session_id for x in restarted.status().sessions}
                >= {"s-fast", "s-slow"}
            )
        )
        assert (health.pid is not None, "s-slow" in held_before) == (True, False)
    finally:
        resolver.gate.set()
        await restarted.stop()


async def test_stop_cancels_a_restore_that_is_still_running(
    harness: Harness,
) -> None:
    await _keep(harness, "s-slow", "/work/slow")
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    resolver = GatedResolver(harness.relays_dir, slow="slow")

    restarted = await _start(harness, resolver)
    await asyncio.wait_for(resolver.reached.wait(), START_DEADLINE)
    async with asyncio.timeout(START_DEADLINE):
        await restarted.stop()

    assert _restore_tasks() == []
