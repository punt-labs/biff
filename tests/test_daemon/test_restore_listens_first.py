"""biffd binds its listener and answers /health before it finishes restoring."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.operations.resolver import ResolveError
from biff.daemon.operations.session_restore import SessionRestore
from biff.daemon.stores.harness_records import HarnessRecords
from biff.daemon.stores.server import BiffDaemon
from biff.wire.supervision.health import HealthProbe
from tests.test_daemon.claude_seats import until
from tests.test_daemon.conftest import FakeResolver

if TYPE_CHECKING:
    from biff.daemon.operations.harness_record_port import KeptSession
    from biff.daemon.operations.relays import ResolvedSession
    from biff.daemon.operations.resolver import SessionResolver
    from biff.wire.frame_client import ClientType, Hello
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


async def _start(harness: Harness, resolver: SessionResolver) -> BiffDaemon:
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


class FirstGatedResolver:
    """Holds only the first resolve of the repository named *slow*, as a restore's."""

    def __init__(self, base: Path, slow: str) -> None:
        self._inner = FakeResolver(base)
        self._slow = slow
        self.gate = asyncio.Event()
        self.reached = asyncio.Event()
        self._held = False

    async def resolve(self, hello: Hello) -> ResolvedSession:
        if Path(hello.cwd).name == self._slow and not self._held:
            self._held = True
            self.reached.set()
            await self.gate.wait()
        return await self._inner.resolve(hello)


def _records_dir(harness: Harness) -> Path:
    return harness.sessions.root.parent / "harness-sessions"


async def _kept_then_restarting(
    harness: Harness, run: str = "a1"
) -> tuple[BiffDaemon, FirstGatedResolver]:
    """Keep s-slow, restart the daemon, and hold its restore at the first resolve."""
    client = await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=harness.daemon.port,
        identity=ClientIdentity(
            client="mcp",
            session_id="s-slow",
            main_agent_id=run,
            cwd="/work/slow",
            user="kai",
        ),
    )
    await client.close()
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    resolver = FirstGatedResolver(harness.relays_dir, slow="slow")
    restarted = await _start(harness, resolver)
    await asyncio.wait_for(resolver.reached.wait(), START_DEADLINE)
    return restarted, resolver


async def _hello(
    harness: Harness, daemon: BiffDaemon, run: str, *, client: ClientType = "mcp"
) -> DaemonClient:
    return await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=daemon.port,
        identity=ClientIdentity(
            client=client,
            session_id="s-slow",
            main_agent_id=run,
            cwd="/work/slow",
            user="kai",
        ),
    )


async def test_a_hello_with_a_new_run_during_the_restore_keeps_its_connection(
    harness: Harness,
) -> None:
    restarted, resolver = await _kept_then_restarting(harness)
    try:
        arriving = asyncio.create_task(_hello(harness, restarted, "a2"))
        await asyncio.sleep(0.2)  # the hello is at the daemon, behind the restore
        resolver.gate.set()
        live = await asyncio.wait_for(arriving, START_DEADLINE)
        harness.clients.append(live)
        await restarted.restored()

        reply = await live.request("status")  # a refused connection raises here
        (held,) = restarted.status().sessions
        assert (reply is not None, held.run, held.attached) == (True, "a2", 1)
    finally:
        resolver.gate.set()
        await restarted.stop()


async def test_a_hello_with_the_same_run_during_the_restore_stays_attached(
    harness: Harness,
) -> None:
    restarted, resolver = await _kept_then_restarting(harness)
    try:
        arriving = asyncio.create_task(_hello(harness, restarted, "a1"))
        await asyncio.sleep(0.2)
        resolver.gate.set()
        live = await asyncio.wait_for(arriving, START_DEADLINE)
        harness.clients.append(live)
        await restarted.restored()

        (held,) = restarted.status().sessions
        (record,) = HarnessRecords(_records_dir(harness)).load()
        # The restore neither rested the live session nor marked its record dormant.
        assert (held.run, held.attached, record.dormant_since) == ("a1", 1, None)
    finally:
        resolver.gate.set()
        await restarted.stop()


async def test_an_end_during_the_restore_ends_the_session_it_restores(
    harness: Harness,
) -> None:
    restarted, resolver = await _kept_then_restarting(harness)
    try:
        ending = asyncio.create_task(_hello_ending(harness, restarted))
        await asyncio.sleep(0.2)
        resolver.gate.set()
        ender = await asyncio.wait_for(ending, START_DEADLINE)
        harness.clients.append(ender)
        await ender.request("end")
        await restarted.restored()

        assert restarted.status().sessions == ()
    finally:
        resolver.gate.set()
        await restarted.stop()


async def _hello_ending(harness: Harness, daemon: BiffDaemon) -> DaemonClient:
    return await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=daemon.port,
        identity=ClientIdentity(
            client="mcp",
            session_id="s-slow",
            main_agent_id="a1",
            cwd="/work/slow",
            user="kai",
            ends=True,
        ),
    )


async def _hello_current_run(harness: Harness, daemon: BiffDaemon) -> DaemonClient:
    return await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=daemon.port,
        identity=ClientIdentity(
            client="hook",
            session_id="s-slow",
            main_agent_id="a1",
            cwd="/work/slow",
            user="kai",
            current_run_only=True,
        ),
    )


async def test_a_prompt_hello_during_the_restore_finds_its_session(
    harness: Harness,
) -> None:
    restarted, resolver = await _kept_then_restarting(harness)
    try:
        arriving = asyncio.create_task(_hello_current_run(harness, restarted))
        await asyncio.sleep(0.2)
        resolver.gate.set()
        prompt = await asyncio.wait_for(arriving, START_DEADLINE)
        harness.clients.append(prompt)
        await restarted.restored()

        assert [x.session_id for x in restarted.status().sessions] == ["s-slow"]
    finally:
        resolver.gate.set()
        await restarted.stop()


async def test_an_unreadable_record_store_fails_the_start(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    await harness.daemon.stop()

    def unreadable(_self: HarnessRecords) -> tuple[KeptSession, ...]:
        msg = "the record store is unreadable"
        raise OSError(msg)

    monkeypatch.setattr(HarnessRecords, "load", unreadable)

    with pytest.raises(OSError, match="unreadable"):
        await _start(harness, GatedResolver(harness.relays_dir, slow="slow"))

    assert not (harness.run_dir.path / "serve.port").exists()


class AnyFirstGatedResolver:
    """Holds the first resolve of any repository and names the session it held."""

    def __init__(self, base: Path) -> None:
        self._inner = FakeResolver(base)
        self.gate = asyncio.Event()
        self.reached = asyncio.Event()
        self.held_cwd = ""

    async def resolve(self, hello: Hello) -> ResolvedSession:
        if not self.held_cwd:
            self.held_cwd = hello.cwd
            self.reached.set()
            await self.gate.wait()
        return await self._inner.resolve(hello)


async def _two_kept_then_restarting(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> tuple[BiffDaemon, AnyFirstGatedResolver, str, str]:
    """Keep two sessions, restart with one restore at a time, and hold the first.

    Returns the daemon, the resolver, the session held and the session queued.
    """
    monkeypatch.setattr(SessionRestore, "CONCURRENCY", 1)
    for session_id, cwd in (("s-a", "/work/a"), ("s-b", "/work/b")):
        await _keep(harness, session_id, cwd)
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    resolver = AnyFirstGatedResolver(harness.relays_dir)
    restarted = await _start(harness, resolver)
    await asyncio.wait_for(resolver.reached.wait(), START_DEADLINE)
    held = "s-a" if resolver.held_cwd == "/work/a" else "s-b"
    return restarted, resolver, held, "s-b" if held == "s-a" else "s-a"


async def _hello_for(
    harness: Harness, daemon: BiffDaemon, session_id: str, *, ends: bool
) -> DaemonClient:
    return await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=daemon.port,
        identity=ClientIdentity(
            client="mcp",
            session_id=session_id,
            main_agent_id="a1",
            cwd="/work/a" if session_id == "s-a" else "/work/b",
            user="kai",
            ends=ends,
        ),
    )


async def test_an_end_for_a_session_still_queued_ends_it_once_restored(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    restarted, resolver, _held, queued = await _two_kept_then_restarting(
        harness, monkeypatch
    )
    try:
        ending = asyncio.create_task(_hello_for(harness, restarted, queued, ends=True))
        await asyncio.sleep(0.2)  # the end is at the daemon, behind the held restore
        resolver.gate.set()
        ender = await asyncio.wait_for(ending, START_DEADLINE)  # refused if unfixed
        harness.clients.append(ender)
        await ender.request("end")
        await restarted.restored()

        assert queued not in {x.session_id for x in restarted.status().sessions}
    finally:
        resolver.gate.set()
        await restarted.stop()


class UnusableForA:
    """Fails the resolve of /work/a as a repository with no usable configuration."""

    def __init__(self, base: Path) -> None:
        self._inner = FakeResolver(base)

    async def resolve(self, hello: Hello) -> ResolvedSession:
        if hello.cwd == "/work/a":
            msg = "no usable configuration"
            raise ResolveError(msg)
        return await self._inner.resolve(hello)


async def test_one_session_that_cannot_be_restored_does_not_stop_the_others(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    for session_id, cwd in (("s-a", "/work/a"), ("s-b", "/work/b")):
        await _keep(harness, session_id, cwd)
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    real_is_dir = Path.is_dir

    def is_dir(self: Path) -> bool:
        if self.name == "a":
            msg = "the parent directory cannot be searched"
            raise PermissionError(msg)
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", is_dir)

    restarted = await _start(harness, UnusableForA(harness.relays_dir))
    try:
        await restarted.restored()
        assert {x.session_id for x in restarted.status().sessions} == {"s-b"}
    finally:
        await restarted.stop()


async def test_a_record_directory_that_cannot_be_listed_fails_the_start(
    harness: Harness,
) -> None:
    await _keep(harness, "s-a", "/work/a")
    await until(lambda: all(x.attached == 0 for x in harness.daemon.status().sessions))
    await harness.daemon.stop()
    records = _records_dir(harness)
    records.chmod(0)
    try:
        with pytest.raises(PermissionError):
            await _start(harness, FakeResolver(harness.relays_dir))
    finally:
        records.chmod(0o700)
