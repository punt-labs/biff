"""A real in-process biffd with MCP servers on it: the rig daemon-backed tests share.

A test asks for ``kai`` and ``eric`` and calls tools the way the integration tests
always have (``await kai.call("plan", message="...")``); behind each client is an
MCP server that asks a real ``BiffDaemon`` for its reads and writes, over a local
relay (or any relay the test's *relay_factory* builds, a ``NatsRelay`` included).

Import the fixtures into a ``conftest.py`` to use them::

    from tests._daemon_rig import (
        biff_client, config, eric, eric_client, eric_state, kai, kai_client,
        kai_state, recorder, rig, shared_data_dir, state, transcript,
    )

    __all__ = [...]  # the same names

A client's state is built as ``biff mcp`` builds it: biffd holds the session's
presence.  The state's ``relay`` is a ``LocalRelay`` over the data directory
biffd's relay uses, so a test can seed and read it; the daemon registers sessions
from ``/test`` on host ``test-host``.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Unpack, cast, final
from weakref import WeakKeyDictionary

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.caller_identity import CALLER_KEY
from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.relays import ResolvedSession
from biff.daemon.server import ATTACH_SECONDS, REQUEST_SECONDS, BiffDaemon
from biff.daemon.session_store import CliSessionStore
from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.run_dir import RunDir
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.server_factory import ServerFactory
from biff.server.state import ServerState
from biff.testing import RecordingClient, Transcript
from biff.testing.caller import StampedClient, bound_to, caller_for
from tests._mcp_golden import isolate_machine
from tests._resolved import without_checkout
from tests._state import create_state
from tests._transcripts import save_if_marked

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Callable, Generator

    from pydantic import JsonValue

    from biff.caller_identity import CallerIdentity
    from biff.client.held_reply import HeldReply
    from biff.frame_client import Hello
    from biff.relay_port import Relay
    from biff.server.channel_server import ChannelServer
    from biff.testing import NotificationTracker
    from tests._state import StateFields

__all__ = [
    "REPO",
    "DaemonCaller",
    "DaemonRig",
    "RigRepo",
    "SessionRecordingClient",
    "biff_client",
    "config",
    "eric",
    "eric_client",
    "eric_state",
    "kai",
    "kai_client",
    "kai_state",
    "local_relay",
    "recorder",
    "relay",
    "rig",
    "running",
    "shared_data_dir",
    "state",
    "transcript",
]

REPO = "_test-integration"
_MAIN_CWD = "/test"
# One machine per test: the first rig isolates HOME, the rest reuse it.
_MACHINES: WeakKeyDictionary[pytest.MonkeyPatch, int] = WeakKeyDictionary()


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
        self._configs: dict[tuple[str, str], BiffConfig] = {}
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

    def configure(self, repo: RigRepo, config: BiffConfig) -> None:
        """Resolve *config*'s user, from *repo*'s directory, to *config*."""
        self._configs[config.user, repo.cwd] = config

    async def resolve(self, hello: Hello) -> ResolvedSession:
        repo = self._by_cwd.get(hello.cwd, self._main)
        user = hello.user or "kai"
        config = self._configs.get(
            (user, repo.cwd), BiffConfig(user=user, repo_name=repo.name)
        )
        data_dir = repo.data_dir
        if self.moved and repo is self._main:
            data_dir = repo.data_dir.parent / "moved"
        return without_checkout(config=config, data_dir=data_dir)


def local_relay(resolved: ResolvedSession) -> Relay:
    """Build the file-backed relay a session's data directory names."""
    return LocalRelay(resolved.data_dir)


@final
@dataclass
class SessionRecordingClient(RecordingClient):
    """A recording client whose calls name one session, not ``test-session``.

    ``RecordingClient`` declares the default caller itself, ahead of the stamped
    client under it, so the session has to be declared here.  An unstamped
    client names none, as its raw client sends none, so a call acts as the
    server's launch identity.
    """

    session: str = ""
    stamped: bool = True

    async def call(self, tool_name: str, **kwargs: object) -> str:
        """Call *tool_name* as this client's session unless the call names another."""
        kwargs.setdefault(
            CALLER_KEY, caller_for(self.session) if self.stamped else None
        )
        return await super().call(tool_name, **kwargs)


@final
@dataclass(frozen=True)
class DaemonCaller:
    """One user's MCP client, whose every call names that user's own session.

    ``client`` and ``transcript`` are what a ``RecordingClient`` carries, so a
    test that read ``kai.client`` or ``kai.transcript`` reads them here.
    """

    user: str
    client: StampedClient
    recording: SessionRecordingClient
    state: ServerState
    session_id: str
    server: ChannelServer[ServerState]
    relay: Relay

    @property
    def transcript(self) -> Transcript:
        """The calls this client has made, with their replies."""
        return self.recording.transcript

    async def call(self, tool: str, **args: object) -> str:
        """Call *tool* as this user's session and return its text.

        ``call``, ``recording`` and ``client`` all name the user's session, so the
        three act as the same session.  ``_caller=...`` acts as another caller.
        ``_caller=None`` is not "no caller": the stamped client fills in the user's
        session, as it fills in its default for every fixture.  A
        client made with ``stamped=False`` sends no ``_caller`` at all.
        """
        return await self.recording.call(tool, **args)


@dataclass
class DaemonRig:
    """A daemon, and the MCP servers of the users that reach it."""

    base: Path
    daemon: BiffDaemon
    run_dir: RunDir
    resolver: _Repos
    session_suffix: str = ""
    asked: list[str] = field(default_factory=list[str])
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    states: dict[str, ServerState] = field(default_factory=dict[str, ServerState])
    connected: list[DaemonClient] = field(default_factory=list[DaemonClient])
    handshakes: int = 0
    # Every request the clients' feeds finished, and each subscription, in order
    # (``asked`` holds the tool calls; a feed's own requests are not among them).
    wire: list[str] = field(default_factory=list[str])
    links: list[McpLink] = field(default_factory=list[McpLink])
    transcript: Transcript = field(default_factory=lambda: Transcript(title=""))

    async def feed_summarized(self, *, after: int = 0, timeout: float = 10.0) -> None:
        """Wait until a feed's subscription is up and its starting summary applied.

        A feed subscribes some time after the first call binds it, and biffd reads a
        session's mail and wall afresh when the subscription starts, so a post made
        before then is in the starting summary and proves no push.  The feed's
        ``subscribe`` is followed by its own ``arrivals`` read and then by one more
        for the ``unread`` event biffd sends once it has read the session.  The
        descriptions' own refresh after the attaching call reads the session once
        more, a moment later, so the wait ends when the clients have gone quiet
        (:meth:`quiet`).  Anything posted next can only be found by a push.  *after* is
        ``len(wire)`` taken before the feed that is awaited began, for a rig whose
        earlier feeds have already subscribed.

        Raises:
            TimeoutError: The subscription was not up and summarized in *timeout*.
        """
        async with asyncio.timeout(timeout):
            while True:
                seen = self.wire[after:]
                if "subscribe" in seen:
                    later = seen[seen.index("subscribe") + 1 :]
                    if later.count("arrivals") >= 2:
                        break
                await asyncio.sleep(0.02)
        await self.quiet(timeout=timeout)

    async def quiet(self, *, for_seconds: float = 0.4, timeout: float = 10.0) -> None:
        """Wait until the clients have asked biffd nothing for *for_seconds*.

        What a session's attach sets going (a feed's reads, the descriptions'
        refresh after a call) finishes some time after the attach returns; a test
        that counts what idle costs starts counting once it has.

        Raises:
            TimeoutError: The clients kept asking for *timeout* seconds.
        """
        loop = asyncio.get_running_loop()
        async with asyncio.timeout(timeout):
            seen, since = -1, loop.time()
            while loop.time() - since < for_seconds:
                await asyncio.sleep(0.02)
                if (now := len(self.asked) + len(self.wire)) != seen:
                    seen, since = now, loop.time()

    def repo(self, name: str) -> RigRepo:
        """Return the repository *name*, giving it a relay directory of its own."""
        return self.resolver.add(
            RigRepo(name, f"/work/{name}", self.base.parent / "repos" / name)
        )

    def link(
        self,
        user: str,
        settle: float = 5.0,
        *,
        repo: RigRepo | None = None,
        refuse: Callable[[int], ConnectionError | None] | None = None,
    ) -> McpLink:
        """Return *user*'s link to the daemon, from *repo*'s directory.

        The rig closes every link it hands out when it stops.  *refuse* is asked,
        with the number of the handshake the rig is on (``handshakes``, counting
        from 1), the error biffd's hello fails with, or ``None`` to let it through.
        """
        cwd = (repo or self.resolver.main).cwd

        async def connect(identity: ClientIdentity) -> DaemonClient:
            self.handshakes += 1
            if refuse is not None and (error := refuse(self.handshakes)) is not None:
                raise error
            client = await DaemonClient.connect(
                run_dir=self.run_dir, port=self.daemon.port, identity=identity
            )
            self.connected.append(client)
            return client

        link = McpLink(user=user, cwd=cwd, connect=connect, settle_seconds=settle)
        self.links.append(link)
        return link

    async def client(
        self,
        user: str,
        link: McpLink | None = None,
        *,
        repo: RigRepo | None = None,
        session_id: str | None = None,
        config: BiffConfig | None = None,
        bound: bool = True,
        tracker: NotificationTracker | None = None,
        default_caller: CallerIdentity | None = None,
        stamped: bool = True,
        feed: bool = False,
        **fields: Unpack[StateFields],
    ) -> DaemonCaller:
        """Return *user*'s MCP client, over a server that asks biffd for reads.

        The server's state is bound to the client's session, so
        ``session_key_of(state)`` reads before the first call.  *session_id* names
        that session (``<user>-session`` by default, with the rig's suffix when
        rigs share a relay).  *config* is the user's configuration (``kind``,
        ``launched_by``, ``poll_interval`` ...): the state has it and biffd
        registers the user's session with it.  A config that names a repository
        puts the client in that repository (``rig.repo(name)``); one that names a
        repository other than *repo* is refused.  *bound* false leaves the state
        unbound until the first call, as a server's is, for a test that installs
        something on it first.  *default_caller* is the launch identity of
        ``biff mcp --user`` (``CallerPolicy.for_launch``), which the server acts as
        for a call that names none; with *stamped* false the client sends no
        ``_caller`` at all, so such a call can be made.  A *tracker* makes the client
        one of the legacy handshake, whose notifications the tracker counts.  *feed*
        has the server's tool descriptions and status file follow biffd's arrivals
        subscription, as ``biff mcp`` does; the feed binds on the first call, so it
        needs *bound* false.  *fields*
        are the optional fields of the state (``dormant``, ``repo_root``,
        ``unread_path`` ...), as
        ``create_state`` takes; ``tty`` is not one the daemon honours: biffd names
        each user's sessions ``tty1``, ``tty2`` in the order they first call.
        """
        if config is not None and config.user != user:
            msg = f"config is for user {config.user!r}, but the client is {user!r}"
            raise ValueError(msg)
        if feed and bound:
            msg = "a fed client binds on its first call: pass bound=False"
            raise ValueError(msg)
        where = self._repo_of(repo, config)
        session = session_id or f"{user}-session{self.session_suffix}"
        # The state has no relay; a test seeds and reads the one biffd holds,
        # through the files it shares, on the caller's ``relay``.
        given = (config or BiffConfig(user=user, repo_name=where.name)).model_copy(
            update={"repo_name": where.name}
        )
        self.resolver.configure(where, given)
        state = create_state(given, **fields)
        if bound:
            bound_to(state, session)
        key = user if where is self.resolver.main else f"{user}@{where.name}"
        self.states[key] = state
        if link is None:
            link = self.link(user, repo=where)
        elif link not in self.links:
            self.links.append(link)
        if feed:  # the emitter is replaced before the server is created
            channel = McpAssembly.feed_channel_from(link, state)
            self.stack.push_async_callback(channel.close)
        server = ServerFactory.create_server(state, default_caller=default_caller)
        McpAssembly.answer_from(link, server, state)
        legacy: dict[str, object] = (
            {} if tracker is None else {"message_handler": tracker, "mode": "legacy"}
        )
        client = StampedClient.declaring(
            caller_for(session) if stamped else None,
            FastMCPTransport(server),
            **legacy,
        )
        await self.stack.enter_async_context(client)
        recording = SessionRecordingClient(
            client=client,
            transcript=self.transcript,
            user=user,
            session=session,
            stamped=stamped,
        )
        return DaemonCaller(
            user, client, recording, state, session, server, LocalRelay(where.data_dir)
        )

    async def unbound_client(
        self, user: str, repo_name: str, **fields: Unpack[StateFields]
    ) -> DaemonCaller:
        """Return *user*'s client over a server unbound until its first call.

        That is the state a server starts in; a test that watches the first call
        bind it, or installs something on it first, asks for this.  The client is
        in the repository *repo_name*, served by biffd, and its unread files are
        under the rig's directory unless *fields* name another.
        """
        fields.setdefault("unread_dir", self.base.parent / "unread")
        return await self.client(
            user,
            config=BiffConfig(user=user, repo_name=repo_name),
            bound=False,
            **fields,
        )

    async def attach(
        self,
        config: BiffConfig,
        *,
        feed: bool = False,
        tracker: NotificationTracker | None = None,
        **fields: Unpack[StateFields],
    ) -> DaemonCaller:
        """Return *config*'s user's client once biffd has registered its session.

        The state is unbound until the first call, so the MCP server writes no
        presence of its own: the session's row and its login event are biffd's.
        *feed* and *tracker* are as :meth:`client` takes them.
        """
        caller = await self.client(
            config.user,
            config=config,
            bound=False,
            feed=feed,
            tracker=tracker,
            **fields,
        )
        await caller.call("who")
        return caller

    def _repo_of(self, repo: RigRepo | None, config: BiffConfig | None) -> RigRepo:
        named = config.repo_name if config is not None else ""
        if repo is not None:
            if named and named != repo.name:
                msg = f"config names {named!r}, but the client is in {repo.name!r}"
                raise ValueError(msg)
            return repo
        if named and named != self.resolver.main.name:
            return self.repo(named)
        return self.resolver.main

    async def close(self) -> None:
        """Stop the clients, the links and their settle timers, then the daemon.

        Every step runs even when an earlier one raises.
        """
        async with AsyncExitStack() as steps:
            steps.push_async_callback(self.daemon.stop)
            for client in reversed(self.connected):
                steps.push_async_callback(client.close)
            for link in reversed(self.links):
                steps.push_async_callback(link.close)
            steps.push_async_callback(self.stack.aclose)


@contextmanager
def _private_machine(monkeypatch: pytest.MonkeyPatch, root: Path) -> Generator[None]:
    """Keep the run off the machine it is on, once per test, undone on exit."""
    depth = _MACHINES.get(monkeypatch, 0)
    _MACHINES[monkeypatch] = depth + 1
    try:
        if depth:
            yield
        else:
            with monkeypatch.context() as patch:
                isolate_machine(patch, root)
                patch.setattr("socket.gethostname", lambda: "test-host")
                yield
    finally:
        if depth:
            _MACHINES[monkeypatch] = depth
        else:
            del _MACHINES[monkeypatch]


@asynccontextmanager
async def running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relay_factory: Callable[[ResolvedSession], Relay],
    *,
    relay_dir: Path | None = None,
    repo_name: str = REPO,
    poll_interval: float = 0.02,
    remote: bool = False,
) -> AsyncGenerator[DaemonRig]:
    """A daemon over the relays *relay_factory* builds, counting what clients ask.

    *repo_name* names the main repository, the one ``rig.base`` is the relay of;
    the ``rig`` fixture takes it from the ``config`` fixture.  *relay_dir* is its
    relay data; two rigs given one share a repository and see each other's
    sessions.  Each needs a *tmp_path* of its own, and its clients' default
    session ids carry that directory's name so the same user in two rigs is two
    sessions.  *poll_interval* is how often biffd reads each session's arrivals on
    its own clock; a test that proves a push did the work sets it far above the
    latency it asserts, so only the push can explain the arrival.  *remote* gives
    biffd production's attach and request timeouts, for a relay across the
    internet, whose first dial and stream setup outlast the local ones.
    """
    with _private_machine(monkeypatch, tmp_path / "machine"):
        run_dir = RunDir(tmp_path / "run")
        main = RigRepo(repo_name, _MAIN_CWD, relay_dir or tmp_path / "relay")
        resolver = _Repos(main)
        daemon = BiffDaemon(
            run_dir=run_dir,
            port=0,
            sessions=CliSessionStore(tmp_path / "home" / "sessions"),
            relays=BiffDaemon.Relays(resolver=resolver, relay_factory=relay_factory),
            timings=BiffDaemon.Timings(
                heartbeat_interval=0.05,
                poll_interval=poll_interval,
                attach_timeout=ATTACH_SECONDS if remote else 2.0,
                request_timeout=REQUEST_SECONDS if remote else 5.0,
                read_budget=4000,
                org_refresh_interval=0.05,
            ),
        )
        await daemon.start()
        env = DaemonRig(
            base=resolver.main.data_dir,
            daemon=daemon,
            run_dir=run_dir,
            resolver=resolver,
            session_suffix=f"-{tmp_path.name}" if relay_dir or remote else "",
        )
        original = DaemonClient.request_held

        async def counted(
            self: DaemonClient, method: str, **params: JsonValue
        ) -> HeldReply:
            # Several rigs may wrap one method; each counts only its own clients.
            if any(self is c for c in env.connected):
                env.asked.append(method)
            return await original(self, method, **params)

        request = DaemonClient.request
        subscribe = DaemonClient.subscribe

        async def requested(
            self: DaemonClient, method: str, **params: JsonValue
        ) -> JsonValue:
            result = await request(self, method, **params)
            if any(self is c for c in env.connected):
                env.wire.append(method)
            return result

        async def subscribed(self: DaemonClient) -> None:
            await subscribe(self)
            if any(self is c for c in env.connected):
                env.wire.append("subscribe")

        monkeypatch.setattr(DaemonClient, "request_held", counted)
        monkeypatch.setattr(DaemonClient, "request", requested)
        monkeypatch.setattr(DaemonClient, "subscribe", subscribed)
        try:
            yield env
        finally:
            await env.close()


@pytest.fixture(name="rig")
async def rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    config: BiffConfig,
) -> AsyncIterator[DaemonRig]:
    """A daemon over local relays, with no client on it yet.

    Its transcript is saved under ``tests/transcripts`` when the test is marked
    ``transcript``, as every fixture saves its own.
    """
    async with running(
        tmp_path, monkeypatch, local_relay, repo_name=config.repo_name
    ) as env:
        yield env
    save_if_marked(env.transcript, cast("pytest.Item", request.node))  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture(name="transcript")
def transcript(rig: DaemonRig) -> Transcript:
    """The transcript every client of the rig records into."""
    return rig.transcript


@pytest.fixture(name="kai")
async def kai(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """The MCP client of the user the ``config`` fixture names (kai by default)."""
    return await rig.client(config.user, config=config)


@pytest.fixture(name="eric")
async def eric(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """The MCP client of user eric, in the repository the ``config`` names."""
    return await rig.client(
        "eric", config=BiffConfig(user="eric", repo_name=config.repo_name)
    )


@pytest.fixture(name="state")
def state(kai: DaemonCaller) -> ServerState:
    """The server state behind kai's client, bound to kai's session."""
    return kai.state


@pytest.fixture(name="relay")
def relay(kai: DaemonCaller) -> Relay:
    """The relay a test stages and reads what biffd holds through, as kai's."""
    return kai.relay


@pytest.fixture(name="kai_state")
def kai_state(kai: DaemonCaller) -> ServerState:
    """The server state behind kai's client."""
    return kai.state


@pytest.fixture(name="eric_state")
def eric_state(eric: DaemonCaller) -> ServerState:
    """The server state behind eric's client."""
    return eric.state


@pytest.fixture(name="kai_client")
def kai_client(kai: DaemonCaller) -> StampedClient:
    """The bare MCP client of kai, as ``Client.call_tool`` takes it."""
    return kai.client


@pytest.fixture(name="eric_client")
def eric_client(eric: DaemonCaller) -> StampedClient:
    """The bare MCP client of eric."""
    return eric.client


@pytest.fixture(name="biff_client")
def biff_client(kai: DaemonCaller) -> StampedClient:
    """The bare MCP client of the one user a single-user test has: kai."""
    return kai.client


@pytest.fixture(name="recorder")
def recorder(kai: DaemonCaller) -> RecordingClient:
    """A recording client for the one user a single-user test has: kai."""
    return kai.recording


@pytest.fixture(name="shared_data_dir")
def shared_data_dir(rig: DaemonRig) -> Path:
    """The relay data directory both users share."""
    return rig.base


@pytest.fixture(name="config")
def config() -> BiffConfig:
    """The configuration of user kai in the rig's main repository."""
    return BiffConfig(user="kai", repo_name=REPO)
