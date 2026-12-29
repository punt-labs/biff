"""Fixtures: a running daemon on an ephemeral port over local relays."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, final

import pytest

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.app.interfaces.routes import routes
from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.operations.resolver import ResolveError
from biff.daemon.stores.server import BiffDaemon
from biff.relay import LocalRelay
from biff.wire.identity import resolve_human_identity
from biff.wire.models import BiffConfig
from biff.wire.relay_seed import RelaySeed
from biff.wire.run_dir import RunDir
from biff.wire.session_store import CliSessionStore
from tests._resolved import without_checkout
from tests.test_daemon.talk_bus import TalkBus, TalkBusRelay

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from biff.daemon.domain.relay_port import Relay
    from biff.wire.frame_client import ClientType, Hello


@final
class FakeResolver:
    """Maps a hello to a local relay under ``base / <cwd basename>``.

    Two hellos with the same working directory name share a relay target; the
    user comes from the hello, so one test can seat several users.
    """

    def __init__(self, base: Path) -> None:
        self._base = base

    async def resolve(self, hello: Hello) -> ResolvedSession:
        if Path(hello.cwd).name == "missing":
            msg = f"{hello.cwd} is not a biff repository"
            raise ResolveError(msg)
        name = Path(hello.cwd).name
        if name.startswith("org-"):  # a repo of an org whose repos are discovered
            return without_checkout(
                config=BiffConfig(
                    user=hello.user or "kai", repo_name=name, orgs=("acme",)
                ),
                data_dir=self._base / name,
            )
        if name.startswith("nats-"):  # many repos, one relay server
            config = BiffConfig(
                user=hello.user or "kai", repo_name=name, relay_url="nats://fake"
            )
            return without_checkout(config=config, data_dir=self._base / "nats")
        return without_checkout(
            config=BiffConfig(
                user=hello.user or "kai",
                repo_name="test",
                kind=resolve_human_identity(hello.user or "kai", Path(hello.cwd))[2],
            ),
            data_dir=self._base / name,
        )


@final
class CountingFactory:
    """Builds local relays and counts how many it was asked for."""

    def __init__(self) -> None:
        self.built: list[Path] = []
        self.repos: list[str] = []
        self.relay_type: Callable[[Path], Relay] = LocalRelay

    def __call__(self, resolved: ResolvedSession) -> Relay:
        # A fake NATS relay is one directory per repo, as NatsRelay is one
        # subject namespace per repo on a shared server.
        directory = resolved.data_dir
        if resolved.config.relay_url:
            directory = directory / resolved.config.repo_name
        self.built.append(directory)
        self.repos.append(resolved.config.repo_name)
        return self.relay_type(directory)


@dataclass
class Harness:
    """A running daemon plus the clients a test opened against it."""

    daemon: BiffDaemon
    run_dir: RunDir
    factory: CountingFactory
    sessions: CliSessionStore
    unread_dir: Path
    relays_dir: Path
    clients: list[DaemonClient] = field(default_factory=list[DaemonClient])

    async def connect(
        self,
        session_id: str,
        user: str = "kai",
        *,
        main_agent_id: str = "m1",
        cwd: str = "/work/repo",
        client: ClientType = "cli",
    ) -> DaemonClient:
        connected = await DaemonClient.connect(
            run_dir=self.run_dir,
            port=self.daemon.port,
            identity=ClientIdentity(
                client=client,
                session_id=session_id,
                main_agent_id=main_agent_id,
                cwd=cwd,
                user=user,
            ),
        )
        self.clients.append(connected)
        return connected


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A git repository the command runs in, with its own home directory."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    path = tmp_path / "work" / "test"
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def bus(harness: Harness) -> TalkBus:
    """Make every relay the daemon builds carry talk over one shared bus."""
    shared = TalkBus()

    def build(path: Path) -> Relay:
        return TalkBusRelay(path, shared)

    harness.factory.relay_type = build
    return shared


@pytest.fixture
def relay_seed() -> RelaySeed:
    """The relay settings the daemon is started with; a module overrides this."""
    return RelaySeed.of({})


@pytest.fixture
async def harness(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    relay_seed: RelaySeed,
) -> AsyncIterator[Harness]:
    """Run a daemon; ``indirect`` parametrization sets its attach and request deadline.

    The default is generous because a test machine under load (a full suite
    beside other builds) can take over a second to answer one request; a test
    that proves a deadline expires passes a short one of its own.
    """
    deadline = getattr(request, "param", 5.0)
    run_dir = RunDir(tmp_path / "run")
    factory = CountingFactory()
    # The daemon finds the session store and the hook's activity stamps under
    # the user's home directory, so the test's home is the one it builds below.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    biff_home = tmp_path / "home" / ".punt-labs" / "biff"
    sessions = CliSessionStore(biff_home / "sessions")
    unread_dir = biff_home / "unread"
    daemon = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=sessions,
        relays=BiffDaemon.Relays(
            resolver=FakeResolver(tmp_path / "relays"),
            relay_factory=factory,
            relay_seed=relay_seed,
        ),
        timings=BiffDaemon.Timings(
            heartbeat_interval=0.05,
            poll_interval=0.02,
            attach_timeout=deadline,
            request_timeout=deadline,
            read_budget=4000,
            org_refresh_interval=0.05,
        ),
    )
    await daemon.start(routes)
    env = Harness(
        daemon=daemon,
        run_dir=run_dir,
        factory=factory,
        sessions=sessions,
        unread_dir=unread_dir,
        relays_dir=tmp_path / "relays",
    )
    yield env
    for connected in env.clients:
        await connected.close()
    await daemon.stop()
