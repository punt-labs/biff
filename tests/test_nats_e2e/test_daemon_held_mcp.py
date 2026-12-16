"""A daemon-held MCP server shows what arrives and opens no relay connection.

Two sessions share a real biffd and a real nats-server.  Session A is an MCP server
whose session biffd holds; session B writes to it.  What A shows (the tool
descriptions, the status file) comes from biffd's ``arrivals`` snapshot, and the
nats-server's own connection list proves A's process never dialled: the only
connections are the ones biffd holds, which carry the name the test gives them.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import subprocess
import urllib.request
import uuid
from contextlib import AsyncExitStack
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.stores.server import BiffDaemon
from biff.nats_relay import NatsRelay
from biff.server.daemon_channel import DaemonChannelFeed
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.process_session import PROCESS_SESSION
from biff.server.server_factory import ServerFactory
from biff.testing.caller import StampedClient, caller_for
from biff.wire.models import BiffConfig
from biff.wire.run_dir import RunDir
from biff.wire.session_routing import SessionRouting
from biff.wire.session_store import CliSessionStore
from biff.wire.unread import read_session_unread
from tests._mcp_golden import isolate_machine
from tests._resolved import without_checkout
from tests._state import create_state

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator
    from pathlib import Path

    from fastmcp import FastMCP

    from biff.daemon.domain.relay_port import Relay
    from biff.server.state import ServerState
    from biff.wire.frame_client import Hello
    from biff.wire.frames import Event

pytestmark = pytest.mark.nats_local

DAEMON_RELAY_NAME: Final = "biffd-pool"
_WITHIN: Final = 8.0


@dataclass(frozen=True)
class _Nats:
    """A nats-server with JetStream, and the monitor port that lists its clients."""

    url: str
    monitor: int

    async def client_names(self) -> list[str]:
        """Return the name of every client connected to the server now."""

        def fetch() -> list[str]:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{self.monitor}/connz", timeout=2
            ) as reply:
                connz = cast("dict[str, list[dict[str, str]]]", json.load(reply))
            return [c.get("name", "") for c in connz["connections"]]

        return await asyncio.to_thread(fetch)


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def nats(tmp_path_factory: pytest.TempPathFactory) -> Iterator[_Nats]:
    exe = shutil.which("nats-server")
    if exe is None:
        pytest.skip("nats-server not found on PATH")
    port, monitor = _free_port(), _free_port()
    store = tmp_path_factory.mktemp("held-mcp-jetstream")
    proc = subprocess.Popen(  # noqa: S603
        [exe, "-js", "-sd", str(store), "-p", str(port), "-m", str(monitor)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            with socket.create_connection(("127.0.0.1", monitor), timeout=0.1):
                break
        except OSError:
            continue
    yield _Nats(f"nats://127.0.0.1:{port}", monitor)
    proc.terminate()
    proc.wait(timeout=5)


class _Resolver:
    def __init__(self, url: str, repo: str, base: Path) -> None:
        self._url, self._repo, self._base = url, repo, base

    async def resolve(self, hello: Hello) -> ResolvedSession:
        config = BiffConfig(user=hello.user, repo_name=self._repo, relay_url=self._url)
        return without_checkout(config=config, data_dir=self._base)


def _daemon_relay(url: str) -> Callable[[ResolvedSession], Relay]:
    """Build biffd's relays under a name no MCP process uses."""
    return lambda resolved: NatsRelay(
        url=url, repo_name=resolved.config.repo_name, name=DAEMON_RELAY_NAME
    )


@dataclass
class _Rig:
    repo: str
    nats: _Nats
    daemon: BiffDaemon
    run_dir: RunDir
    base: Path
    stack: AsyncExitStack
    heard: asyncio.Event

    def link(self, user: str) -> McpLink:
        async def connect(identity: ClientIdentity) -> DaemonClient:
            client = await DaemonClient.connect(
                run_dir=self.run_dir, port=self.daemon.port, identity=identity
            )
            self.stack.push_async_callback(client.close)
            return client

        return McpLink(user=user, cwd="/work/repo", connect=connect)

    async def peer(self, user: str, session_id: str) -> DaemonClient:
        """Return a plain biffd client for *user*: no MCP server, no relay."""
        client = await DaemonClient.connect(
            run_dir=self.run_dir,
            port=self.daemon.port,
            identity=ClientIdentity(
                client="cli", session_id=session_id, cwd="/work/repo", user=user
            ),
        )
        self.stack.push_async_callback(client.close)
        return client

    async def held_server(self, user: str, session_id: str) -> _Held:
        """Start an MCP server whose session biffd holds, and bind it."""
        unread = self.base / f"unread-{session_id}"
        state = create_state(
            BiffConfig(user=user, repo_name=self.repo, relay_url=self.nats.url),
            unread_dir=unread,
        )
        link = self.link(user)
        feed = McpAssembly.feed_channel_from(link, state)
        server = ServerFactory.create_server(state)
        McpAssembly.answer_from(link, server, state)
        stamped = StampedClient.declaring(
            caller_for(session_id), FastMCPTransport(server)
        )
        await self.stack.enter_async_context(stamped)
        await stamped.call_tool("who", {})  # the first call binds the session
        # biffd's first event on the feed's subscription is its summary, sent once
        # the subscription listens for talk frames; an invite sent before it is
        # held for talk_read, not announced.
        async with asyncio.timeout(_WITHIN):
            await self.heard.wait()
        self.stack.push_async_callback(feed.close)
        path = SessionRouting(session_id).unread_path(unread)
        return _Held(server, state, path, stamped)


@dataclass(frozen=True)
class _Held:
    server: FastMCP[ServerState]
    state: ServerState
    unread_file: Path
    stamped: StampedClient

    async def description(self, tool: str) -> str:
        found = await self.server.get_tool(tool)
        assert found is not None
        return found.description or ""

    async def eventually(self, tool: str, text: str) -> None:
        """Wait until *tool*'s description contains *text*."""
        try:
            async with asyncio.timeout(_WITHIN):
                while text not in await self.description(tool):
                    await asyncio.sleep(0.02)
        except TimeoutError:
            pytest.fail(f"{tool} never said {text!r}: {await self.description(tool)!r}")

    async def eventually_file(self, what: str, ok: Callable[[int, str], bool]) -> None:
        """Wait until the status file satisfies *ok* (count, display text)."""
        try:
            async with asyncio.timeout(_WITHIN):
                while True:
                    shown = read_session_unread(self.unread_file)
                    if shown is not None and ok(
                        shown.count, " ".join(i.text for i in shown.display_items)
                    ):
                        return
                    await asyncio.sleep(0.02)
        except TimeoutError:
            pytest.fail(f"the status file never showed {what}")


@pytest.fixture
async def rig(
    nats: _Nats, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Rig]:
    isolate_machine(monkeypatch, tmp_path / "machine")
    heard = asyncio.Event()
    take = DaemonChannelFeed._take  # pyright: ignore[reportPrivateUsage]

    def taken(self: DaemonChannelFeed, event: Event) -> None:
        heard.set()
        take(self, event)

    monkeypatch.setattr(DaemonChannelFeed, "_take", taken)
    run_dir = RunDir(tmp_path / "run")
    repo = f"_held-{uuid.uuid4().hex[:8]}"  # one nats-server serves every test
    daemon = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=CliSessionStore(tmp_path / "sessions"),
        relays=BiffDaemon.Relays(
            resolver=_Resolver(nats.url, repo, tmp_path / "relay"),
            relay_factory=_daemon_relay(nats.url),
        ),
        timings=BiffDaemon.Timings(
            read_budget=4000, attach_timeout=_WITHIN, request_timeout=_WITHIN
        ),
    )
    await daemon.start()
    stack = AsyncExitStack()
    yield _Rig(repo, nats, daemon, run_dir, tmp_path, stack, heard)
    await stack.aclose()
    await daemon.stop()


async def test_mail_shows_in_the_description_and_the_status_file(rig: _Rig) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")

    await eric.request("write", to="kai", message="ship it")

    await kai.eventually("read_messages", "(1 unread)")
    await kai.eventually_file("1 unread", lambda count, _items: count == 1)


async def test_a_talk_invite_shows_in_the_talk_description(rig: _Rig) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")

    await eric.request(
        "talk", to=f"kai:{PROCESS_SESSION.tty_name}", message="got a minute?"
    )

    await kai.eventually("talk", '[TALK] "eric" wants to talk')


async def test_a_wall_shows_in_the_description_and_the_status_file(rig: _Rig) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")

    await eric.request("wall", message="deploy freeze", duration="1h")

    await kai.eventually("wall", "deploy freeze")
    await kai.eventually_file(
        "the wall", lambda _count, items: "deploy freeze" in items
    )


async def test_the_mcp_process_holds_no_relay_connection(rig: _Rig) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")
    await eric.request("write", to="kai", message="ship it")
    await kai.eventually("read_messages", "(1 unread)")

    names = await rig.nats.client_names()

    # biffd holds the connections; a process that dialled would carry NatsRelay's
    # own name, ``biff-<repo>-<user>``.
    assert (
        DAEMON_RELAY_NAME in names,
        [n for n in names if n.startswith("biff-")],
    ) == (
        True,
        [],
    )


async def test_a_second_client_attaches_without_disturbing_the_first(
    rig: _Rig,
) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")
    await rig.link("kai").ask("s-kai", "status")  # the same session, a second client
    await eric.request("write", to="kai", message="after the second client")
    await eric.request(
        "talk", to=f"kai:{PROCESS_SESSION.tty_name}", message="and a talk"
    )

    await kai.eventually("read_messages", "(1 unread)")
    await kai.eventually("talk", '[TALK] "eric" wants to talk')


async def test_a_clear_hangs_up_the_talk_of_the_session_it_left(rig: _Rig) -> None:
    kai = await rig.held_server("kai", "s-kai")
    eric = await rig.peer("eric", "s-eric")
    status = cast("dict[str, object]", await eric.request("status"))["data"]
    eric_tty = cast("dict[str, str]", status)["tty_name"]
    await eric.request("talk", to=f"kai:{PROCESS_SESSION.tty_name}", message="hello")
    beside = rig.link("kai")  # a second client of kai's session accepts the invite
    await beside.ask("s-kai", "talk", to=f"eric:{eric_tty}")
    await beside.close()

    for session in ("s-b", "s-c", "s-d"):  # /clear, three times
        await kai.stamped.call_tool("who", {"_caller": caller_for(session)})

    async with asyncio.timeout(_WITHIN):
        while True:
            reply = cast(
                "dict[str, dict[str, object]]", await eric.request("talk_read")
            )
            if reply["data"].get("phase") == "idle":
                break
            await asyncio.sleep(0.1)
