"""A real in-process biffd with MCP servers on it: the rig daemon-backed tests share.

A test asks for ``kai`` and ``eric`` and calls tools the way the integration tests
always have (``await kai.call("plan", message="...")``); behind each client is an
MCP server that asks a real ``BiffDaemon`` for its reads and writes, over a local
relay (or any relay the test's *relay_factory* builds, a ``NatsRelay`` included).

Import the fixtures into a ``conftest.py`` to use them::

    from tests._daemon_rig import eric, kai, rig, state

    __all__ = ["eric", "kai", "rig", "state"]
"""

from __future__ import annotations

from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Unpack, final

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.caller_identity import CALLER_KEY
from biff.client.connection import ClientIdentity, DaemonClient
from biff.daemon.relays import ResolvedSession
from biff.daemon.server import BiffDaemon
from biff.daemon.session_store import CliSessionStore
from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.run_dir import RunDir
from biff.server.app import create_server
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.state import ServerState
from biff.testing import RecordingClient, Transcript
from biff.testing.caller import StampedClient, caller_for
from tests._mcp_golden import isolate_machine
from tests._state import create_state

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Callable

    from pydantic import JsonValue

    from biff.client.held_reply import HeldReply
    from biff.frame_client import Hello
    from biff.relay import Relay
    from tests._state import StateFields

__all__ = [
    "REPO",
    "DaemonCaller",
    "DaemonRig",
    "RigRepo",
    "eric",
    "kai",
    "local_relay",
    "rig",
    "running",
    "state",
]

REPO = "_test-integration"
_MAIN_CWD = "/work/repo"


@final
@dataclass(frozen=True)
class RigRepo:
    """One repository the rig's daemon serves: its name, directory and relay data."""

    name: str
    cwd: str
    data_dir: Path


@final
class _Repos:
    """Seats each hello in the repository whose directory it names.

    A hello from a directory the rig has not been told of lands in the main
    repository, as every hello did when the rig knew only one.
    """

    def __init__(self, main: RigRepo) -> None:
        self._main = main
        self._by_cwd = {main.cwd: main}
        self.moved = False

    @property
    def main(self) -> RigRepo:
        """The repository every client is in unless a test says otherwise."""
        return self._main

    def add(self, repo: RigRepo) -> RigRepo:
        """Register *repo*, or return the one already registered under its name."""
        known = next((r for r in self._by_cwd.values() if r.name == repo.name), None)
        if known is not None:
            return known
        self._by_cwd[repo.cwd] = repo
        return repo

    async def resolve(self, hello: Hello) -> ResolvedSession:
        repo = self._by_cwd.get(hello.cwd, self._main)
        config = BiffConfig(user=hello.user or "kai", repo_name=repo.name)
        data_dir = repo.data_dir
        if self.moved and repo is self._main:
            data_dir = repo.data_dir.parent / "moved"
        return ResolvedSession(config=config, data_dir=data_dir, repo_root=None)


def local_relay(resolved: ResolvedSession) -> Relay:
    """Build the file-backed relay a session's data directory names."""
    return LocalRelay(resolved.data_dir)


@final
@dataclass(frozen=True)
class DaemonCaller:
    """One user's MCP client, whose every call names that user's own session."""

    user: str
    recording: RecordingClient
    state: ServerState

    @property
    def transcript(self) -> Transcript:
        """The calls this client has made, with their replies."""
        return self.recording.transcript

    async def call(self, tool: str, **args: object) -> str:
        """Call *tool* as this user's session and return its text.

        ``_caller=...`` acts as another caller and ``_caller=None`` sends none,
        as with a ``RecordingClient``.
        """
        if CALLER_KEY not in args:
            args = {**args, CALLER_KEY: caller_for(f"{self.user}-session")}
        return await self.recording.call(tool, **args)


@dataclass
class DaemonRig:
    """A daemon, and the MCP servers of the users that reach it."""

    base: Path
    daemon: BiffDaemon
    run_dir: RunDir
    resolver: _Repos
    asked: list[str] = field(default_factory=list[str])
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    states: dict[str, ServerState] = field(default_factory=dict[str, ServerState])
    connected: list[DaemonClient] = field(default_factory=list[DaemonClient])
    transcript: Transcript = field(default_factory=lambda: Transcript(title=""))

    def repo(self, name: str) -> RigRepo:
        """Return the repository *name*, giving it a relay directory of its own."""
        return self.resolver.add(
            RigRepo(name, f"/work/{name}", self.base.parent / "repos" / name)
        )

    def link(
        self, user: str, settle: float = 5.0, *, repo: RigRepo | None = None
    ) -> McpLink:
        """Return *user*'s link to the daemon, from *repo*'s directory."""
        cwd = (repo or self.resolver.main).cwd

        async def connect(identity: ClientIdentity) -> DaemonClient:
            client = await DaemonClient.connect(
                run_dir=self.run_dir, port=self.daemon.port, identity=identity
            )
            self.connected.append(client)
            return client

        return McpLink(user=user, cwd=cwd, connect=connect, settle_seconds=settle)

    async def client(
        self,
        user: str,
        link: McpLink | None = None,
        *,
        repo: RigRepo | None = None,
        **fields: Unpack[StateFields],
    ) -> DaemonCaller:
        """Return *user*'s MCP client, over a server that asks biffd for reads.

        *fields* are the optional fields of the server's state (``relay``,
        ``dormant``, ``repo_root``, ``unread_path`` ...), as ``create_state`` takes.
        """
        where = repo or self.resolver.main
        fields.setdefault("hostname", "test-host")
        fields.setdefault("pwd", "/test")
        state = create_state(
            BiffConfig(user=user, repo_name=where.name), where.data_dir, **fields
        )
        key = user if where is self.resolver.main else f"{user}@{where.name}"
        self.states[key] = state
        server = create_server(state)
        McpAssembly.answer_from(link or self.link(user, repo=where), server, state)
        stamped = StampedClient(FastMCPTransport(server))
        await self.stack.enter_async_context(stamped)
        recording = RecordingClient(
            client=stamped, transcript=self.transcript, user=user
        )
        return DaemonCaller(user, recording, state)


@asynccontextmanager
async def running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relay_factory: Callable[[ResolvedSession], Relay],
    *,
    relay_dir: Path | None = None,
) -> AsyncGenerator[DaemonRig]:
    """A daemon over the relays *relay_factory* builds, counting what clients ask.

    *relay_dir* is the main repository's relay data; two rigs given one share a
    repository and see each other's sessions.  Each needs a *tmp_path* of its own.
    """
    isolate_machine(monkeypatch, tmp_path / "machine")
    run_dir = RunDir(tmp_path / "run")
    resolver = _Repos(RigRepo(REPO, _MAIN_CWD, relay_dir or tmp_path / "relay"))
    daemon = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=CliSessionStore(tmp_path / "home" / "sessions"),
        resolver=resolver,
        relay_factory=relay_factory,
        heartbeat_interval=0.05,
        poll_interval=0.02,
        attach_timeout=0.5,
        request_timeout=2.0,
        read_budget=4000,
        org_refresh_interval=0.05,
    )
    await daemon.start()
    env = DaemonRig(
        base=resolver.main.data_dir,
        daemon=daemon,
        run_dir=run_dir,
        resolver=resolver,
    )
    original = DaemonClient.request_held

    async def counted(
        self: DaemonClient, method: str, **params: JsonValue
    ) -> HeldReply:
        # Several rigs may wrap one method; each counts only its own clients.
        if any(self is c for c in env.connected):
            env.asked.append(method)
        return await original(self, method, **params)

    monkeypatch.setattr(DaemonClient, "request_held", counted)
    try:
        yield env
    finally:
        await env.stack.aclose()
        await daemon.stop()


@pytest.fixture(name="rig")
async def rig(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[DaemonRig]:
    """A daemon over local relays, with no client on it yet."""
    async with running(tmp_path, monkeypatch, local_relay) as env:
        yield env


@pytest.fixture(name="kai")
async def kai(rig: DaemonRig) -> DaemonCaller:
    """The MCP client of user kai."""
    return await rig.client("kai")


@pytest.fixture(name="eric")
async def eric(rig: DaemonRig) -> DaemonCaller:
    """The MCP client of user eric, in kai's repository."""
    return await rig.client("eric")


@pytest.fixture(name="state")
def state(kai: DaemonCaller) -> ServerState:
    """The server state behind kai's client."""
    return kai.state
