"""The daemon layer of ``docs/specs/nats-relay.tex``: attach, detach, exit, start.

The model's ``attached`` is the set of connections the daemon holds, its relay is
the shared connection of the pool, and ``DaemonExit`` is ``BiffDaemon.stop``.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, cast, final

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonError, DaemonUnreachableError
from biff.client.identity import ClientIdentity
from biff.daemon.domain.refusal import RefusalError
from biff.daemon.operations.relays import RelayPool, ResolvedSession
from biff.daemon.stores.harness_records import HarnessRecords
from biff.daemon.stores.server import BiffDaemon
from biff.relay import LocalRelay
from biff.wire.frame_reply import ErrorCode
from biff.wire.models import BiffConfig
from biff.wire.relay_seed import RelaySeed
from biff.wire.session_store import CliSessionStore
from tests._resolved import without_checkout
from tests.test_daemon.conftest import FakeResolver
from tests.test_daemon.talk_bus import TalkBus, TalkBusRelay

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from biff.wire.models import UserSession
    from tests.test_daemon.conftest import Harness


@final
class ClosingRelay(TalkBusRelay):
    """A talk-bus relay that records what the daemon held when it was closed."""

    _daemon: BiffDaemon
    _closings: list[int]

    def __new__(
        cls, data_dir: Path, bus: TalkBus, daemon: BiffDaemon, closings: list[int]
    ) -> Self:
        self = super().__new__(cls, data_dir, bus)
        self._daemon = daemon
        self._closings = closings
        return self

    async def close(self) -> None:
        self._closings.append(sum(s.attached for s in self._daemon.status().sessions))
        await super().close()


async def _eventually(check: Callable[[], bool]) -> None:
    async with asyncio.timeout(5.0):
        while not check():
            await asyncio.sleep(0.01)


def _attached(harness: Harness) -> int:
    return sum(s.attached for s in harness.daemon.status().sessions)


@pytest.fixture
def closings() -> list[int]:
    """How many clients were attached at each relay close, in order."""
    return []


@pytest.fixture
def watched(harness: Harness, closings: list[int]) -> TalkBus:
    """Make every relay record how many clients were attached when it closed."""
    bus = TalkBus()

    def build(path: Path) -> LocalRelay:
        return ClosingRelay(path, bus, harness.daemon, closings)

    harness.factory.relay_type = build
    return bus


async def _next_daemon(harness: Harness, tmp_path: Path) -> BiffDaemon:
    """Start the daemon that follows the one *harness* stopped, on the same store."""
    biff_home = tmp_path / "home" / ".punt-labs" / "biff"
    daemon = BiffDaemon(
        run_dir=harness.run_dir,
        port=0,
        sessions=CliSessionStore(biff_home / "sessions"),
        relays=BiffDaemon.Relays(
            resolver=FakeResolver(harness.relays_dir),
            relay_factory=harness.factory,
            relay_seed=RelaySeed.of({}),
        ),
        timings=BiffDaemon.Timings(
            heartbeat_interval=0.05,
            poll_interval=0.02,
            attach_timeout=5.0,
            request_timeout=5.0,
            read_budget=4000,
            org_refresh_interval=0.05,
        ),
    )
    await daemon.start()
    return daemon


async def _connect(daemon: BiffDaemon, harness: Harness, who: str) -> DaemonClient:
    client = await DaemonClient.connect(
        run_dir=harness.run_dir,
        port=daemon.port,
        identity=ClientIdentity(
            client="cli",
            session_id=f"s-{who}",
            main_agent_id="m1",
            cwd="/work/repo",
            user=who,
        ),
    )
    harness.clients.append(client)
    return client


@pytest.mark.usefixtures("watched")
async def test_a_daemon_that_exits_holds_no_attached_client(harness: Harness) -> None:
    """DaemonLayerInv: ``daemon = daemonAbsent => attached = {}``."""
    first = await harness.connect("s-kai", "kai")
    await harness.connect("s-eric", "eric")
    assert _attached(harness) == 2
    await harness.daemon.stop()
    assert _attached(harness) == 0
    with pytest.raises(ConnectionLostError):
        await first.request("status")


@pytest.mark.usefixtures("watched")
async def test_a_relay_is_closed_only_after_the_last_client_has_gone(
    harness: Harness, closings: list[int]
) -> None:
    """Close: ``daemon = daemonUp``, ``attached = {}``; and NatsRelayState.

    ``attached /= {} => connState /= closed``: nothing closes the relay while a
    client is attached, and the one close the daemon makes sees none attached.
    """
    await harness.connect("s-kai", "kai")
    await harness.connect("s-eric", "eric")
    await asyncio.sleep(0.2)  # heartbeats and feeds run: still nothing closes
    assert closings == []
    await harness.daemon.stop()
    assert closings == [0]


async def test_a_daemon_that_exits_leaves_a_pristine_relay(
    harness: Harness, watched: TalkBus
) -> None:
    """NatsRelayState: ``daemonAbsent`` means no connection and no subscription."""
    kai = await harness.connect("s-kai", "kai")
    await kai.request("status")
    await _eventually(lambda: watched.total_subscribers() > 0)
    assert harness.daemon.status().relay_connections == 1
    await harness.daemon.stop()
    assert harness.daemon.status().relay_connections == 0
    assert watched.total_subscribers() == 0


async def test_a_client_that_detaches_leaves_the_relay_connection_alone(
    harness: Harness, watched: TalkBus, closings: list[int]
) -> None:
    """ClientDetach: ``attached' = attached \\ {c}``; the connection is unchanged."""
    kai = await harness.connect("s-kai", "kai")
    await kai.request("status")
    relay = watched.relays[0]
    generation = relay.connection_generation
    await kai.close()
    await _eventually(lambda: _attached(harness) == 0)
    assert harness.daemon.status().relay_connections == 1
    assert (watched.relays, relay.connection_generation) == ([relay], generation)
    assert closings == []
    eric = await harness.connect("s-eric", "eric")  # the next client finds it warm
    await eric.request("status")
    assert watched.relays == [relay]


async def test_the_hello_of_a_new_session_dials_the_relay(
    harness: Harness, watched: TalkBus
) -> None:
    """ClientAttach, new session: the hello opens the relay connection.

    The hello writes the session's row through the relay, so the connection is
    held before the client sends any request.
    """
    assert harness.daemon.status().relay_connections == 0
    await harness.connect("s-kai", "kai")
    assert harness.daemon.status().relay_connections == 1
    assert len(watched.relays) == 1


async def test_only_the_last_detach_releases_the_subscriptions(
    harness: Harness, watched: TalkBus
) -> None:
    """ClientDetach: ``subGen`` is kept while a client remains, reset on the last.

    The connection outlives both detaches; only the feeds' subscriptions go.
    """
    first = await harness.connect("s-kai", "kai")
    second = await harness.connect("s-kai", "kai")
    await first.request("status")
    await _eventually(lambda: watched.total_subscribers() > 0)
    held = watched.total_subscribers()
    await first.close()
    await _eventually(lambda: _attached(harness) == 1)
    await asyncio.sleep(0.1)
    assert watched.total_subscribers() == held
    await second.close()
    await _eventually(lambda: _attached(harness) == 0)
    await _eventually(lambda: watched.total_subscribers() == 0)
    assert harness.daemon.status().relay_connections == 1


async def test_a_daemon_wedged_on_its_relay_can_still_exit_and_restart(
    harness: Harness, watched: TalkBus, tmp_path: Path
) -> None:
    """DaemonExit is enabled in every state: the process holding a wedge can die."""
    kai = await harness.connect("s-kai", "kai")
    await kai.request("status")
    relay = watched.relays[0]
    relay.down = True  # the relay no longer answers
    watched.broken = True
    relay.generation += 1
    await asyncio.sleep(0.2)
    async with asyncio.timeout(15.0):
        await harness.daemon.stop()
    relay.down = False
    watched.broken = False
    again = await _next_daemon(harness, tmp_path)
    try:
        client = await _connect(again, harness, "kai")
        reply = cast("dict[str, object]", await client.request("status"))
        assert reply["error"] is False
    finally:
        await again.stop()


async def test_a_restarted_daemon_has_a_fresh_relay_and_keeps_the_sessions(
    harness: Harness, watched: TalkBus, tmp_path: Path
) -> None:
    """DaemonExit: connection, generation and subscriptions reset; KV survives."""
    kai = await harness.connect("s-kai", "kai")
    status = cast("dict[str, dict[str, str]]", await kai.request("status"))
    key = status["data"]["session_key"]
    first = watched.relays[0]
    first.generation += 3
    await harness.daemon.stop()
    again = await _next_daemon(harness, tmp_path)
    try:
        assert again.status().relay_connections == 0  # nothing carried over
        assert watched.total_subscribers() == 0
        survivor = LocalRelay(harness.factory.built[0])
        assert await survivor.get_session(key) is not None  # the presence row stays
        client = await _connect(again, harness, "kai")
        await client.request("status")
        assert again.status().relay_connections == 1
        assert watched.relays[1] is not first
        assert watched.relays[1].connection_generation == 1  # a new relay's first
    finally:
        await again.stop()


async def test_a_daemon_that_starts_dials_nothing_until_the_first_request(
    harness: Harness, watched: TalkBus
) -> None:
    """DaemonStart: a started daemon holds no relay connection and no subscription."""
    assert harness.factory.built == []
    assert harness.daemon.status().relay_connections == 0
    assert (watched.relays, watched.total_subscribers()) == ([], 0)
    kai = await harness.connect("s-kai", "kai")
    await kai.request("status")
    assert harness.daemon.status().relay_connections == 1


async def test_a_daemon_that_is_not_running_opens_no_relay(
    harness: Harness, watched: TalkBus
) -> None:
    """EnsureConnected requires ``daemon = daemonUp``: a client opens no relay."""
    await harness.daemon.stop()
    with pytest.raises(DaemonUnreachableError):
        await harness.connect("s-kai", "kai")
    assert harness.factory.built == []
    assert watched.relays == []


async def test_a_hello_after_the_relays_closed_is_refused_as_relay_closed(
    harness: Harness,
) -> None:
    """ClientAttach needs ``connState /= closed``; ClientAttachRefused names it.

    The refusal reaches the client under its own code, and no relay is built.
    """
    await harness.connect("s-kai", "kai")
    built = len(harness.factory.built)
    await harness.daemon._core.pool.close()
    with pytest.raises(DaemonError) as refused:
        await harness.connect("s-eric", "eric", cwd="/work/other", client="mcp")
    assert refused.value.code == "relay_closed"
    assert len(harness.factory.built) == built
    assert harness.daemon.status().relay_connections == 0
    # ClientAttachRefused is Xi: the refused hello leaves no record to restore.
    records = HarnessRecords(harness.sessions.root.parent / "harness-sessions")
    assert [kept for kept in records.load() if kept.hello.session_id == "s-eric"] == []


async def test_a_closed_pool_hands_out_no_relay(tmp_path: Path) -> None:
    """RelayPool.acquire after close() raises and builds nothing."""
    built: list[ResolvedSession] = []

    def factory(resolved: ResolvedSession) -> LocalRelay:
        built.append(resolved)
        return LocalRelay(resolved.data_dir)

    pool = RelayPool(factory)
    resolved = without_checkout(
        config=BiffConfig(user="kai", repo_name="test"), data_dir=tmp_path
    )
    pool.acquire(resolved)
    await pool.close()
    with pytest.raises(RefusalError) as refused:
        pool.acquire(resolved)
    assert refused.value.reply_error.code is ErrorCode.RELAY_CLOSED
    assert (len(built), pool.connection_count) == (1, 0)


@final
class StallingRelay(LocalRelay):
    """A relay whose first ``get_session`` waits, or fails, as the test says."""

    _entered: asyncio.Event
    _release: asyncio.Event
    _failure: OSError | None

    def __new__(
        cls,
        data_dir: Path,
        *,
        entered: asyncio.Event,
        release: asyncio.Event,
        failure: OSError | None,
    ) -> Self:
        self = super().__new__(cls, data_dir)
        self._entered = entered
        self._release = release
        self._failure = failure
        return self

    async def get_session(self, session_key: str) -> UserSession | None:
        self._entered.set()
        await self._release.wait()
        if self._failure is not None:
            raise self._failure
        return await super().get_session(session_key)


def _kept_ids(harness: Harness) -> list[str]:
    records = HarnessRecords(harness.sessions.root.parent / "harness-sessions")
    return [kept.hello.session_id for kept in records.load()]


async def test_a_register_that_fails_leaves_no_record(harness: Harness) -> None:
    """ClientAttachRefused is Xi: a hello refused after the record was kept drops it."""
    entered, release = asyncio.Event(), asyncio.Event()
    release.set()
    failure = ConnectionRefusedError("relay down")
    harness.factory.relay_type = lambda path: StallingRelay(
        path, entered=entered, release=release, failure=failure
    )
    with pytest.raises(DaemonError) as refused:
        await harness.connect("s-eric", "eric", client="mcp")
    assert refused.value.code == "internal"
    assert _kept_ids(harness) == []


async def test_a_hello_mid_register_when_the_relays_close_is_refused(
    harness: Harness,
) -> None:
    """A hello past ``acquire`` finds the relays closed: refused, nothing kept."""
    entered, release = asyncio.Event(), asyncio.Event()
    harness.factory.relay_type = lambda path: StallingRelay(
        path, entered=entered, release=release, failure=None
    )
    hello = asyncio.create_task(harness.connect("s-eric", "eric", client="mcp"))
    async with asyncio.timeout(5.0):
        await entered.wait()
    await harness.daemon._core.pool.close()
    release.set()
    with pytest.raises(DaemonError) as refused:
        await hello
    assert refused.value.code == "relay_closed"
    assert _kept_ids(harness) == []
    assert harness.daemon.status().sessions == ()


async def test_a_register_that_fails_after_the_relays_close_is_relay_closed(
    harness: Harness,
) -> None:
    """A relay error from a pool closed mid-register is the closed pool's refusal."""
    entered, release = asyncio.Event(), asyncio.Event()
    failure = ConnectionRefusedError("relay closed under register")
    harness.factory.relay_type = lambda path: StallingRelay(
        path, entered=entered, release=release, failure=failure
    )
    hello = asyncio.create_task(harness.connect("s-eric", "eric", client="mcp"))
    async with asyncio.timeout(5.0):
        await entered.wait()
    await harness.daemon._core.pool.close()
    release.set()
    with pytest.raises(DaemonError) as refused:
        await hello
    assert refused.value.code == "relay_closed"
    assert _kept_ids(harness) == []


async def test_a_register_failure_hidden_by_a_closed_pool_is_logged_by_kind_and_place(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    """The refusal says relay_closed; biffd's log keeps what register failed with."""
    entered, release = asyncio.Event(), asyncio.Event()
    failure = ConnectionRefusedError("relay closed under register")
    harness.factory.relay_type = lambda path: StallingRelay(
        path, entered=entered, release=release, failure=failure
    )
    hello = asyncio.create_task(harness.connect("s-eric", "eric", client="mcp"))
    async with asyncio.timeout(5.0):
        await entered.wait()
    await harness.daemon._core.pool.close()
    release.set()
    with (
        caplog.at_level(logging.ERROR, logger="biff.daemon.operations.relays"),
        pytest.raises(DaemonError),
    ):
        await hello

    assert "ConnectionRefusedError" in caplog.text
    assert "relay closed under register" not in caplog.text
