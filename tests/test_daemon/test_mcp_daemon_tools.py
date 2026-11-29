"""The read-only MCP tools, answered by biffd, say what the in-process tools say.

The golden conversation of ``tests/_mcp_golden.py`` runs here with ``who``,
``finger``, ``last`` and ``read_messages`` going through a real daemon; every
other tool still runs in the server's own process.  Both reach one local relay.
"""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, cast, final

import pytest
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError

from biff._stdlib import get_repo_common_root
from biff.client.connection import (
    ClientIdentity,
    ConnectionLostError,
    DaemonClient,
    DaemonError,
    DaemonUnreachableError,
)
from biff.daemon.relays import ResolvedSession
from biff.daemon.server import BiffDaemon
from biff.daemon.session_store import CliSessionStore
from biff.frame_reply import ErrorCode
from biff.markers import (
    clear_plan_marker,
    read_plan_marker,
    read_wall_marker,
    write_wall_marker,
)
from biff.models import BiffConfig, WallPost
from biff.relay import LocalRelay
from biff.run_dir import RunDir
from biff.server.app import create_server
from biff.server.daemon_channel_tools import DaemonChannelAck
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.state import ServerState
from biff.server.tools._activity import DISABLED_NOTICE
from biff.server.tools._descriptions import get_tty_name
from biff.session_routing import SessionRouting
from biff.testing import RecordingClient, Transcript
from biff.testing.caller import StampedClient, caller_for
from biff.unread import read_session_unread
from tests._mcp_golden import (
    STEPS,
    HistoryRelay,
    differences,
    isolate_machine,
    last_table,
)
from tests._state import create_state
from tests.test_daemon.talk_bus import TalkBus, TalkBusRelay

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, AsyncIterator, Callable, Sequence

    from fastmcp.tools import Tool
    from pydantic import JsonValue

    from biff.client.held_reply import HeldReply
    from biff.frame_client import Hello
    from biff.relay import Relay

REPO = "_test-integration"
READS = frozenset({"who", "finger", "last", "read"})


@final
class _OneRepo:
    """Seats every hello in the one repository, on the relay under *base*."""

    def __init__(self, base: Path) -> None:
        self._base = base
        self.moved = False

    async def resolve(self, hello: Hello) -> ResolvedSession:
        config = BiffConfig(user=hello.user or "kai", repo_name=REPO)
        data_dir = self._base.parent / "moved" if self.moved else self._base
        return ResolvedSession(config=config, data_dir=data_dir, repo_root=None)


def _local(resolved: ResolvedSession) -> Relay:
    return LocalRelay(resolved.data_dir)


@dataclass(frozen=True)
class _Caller:
    """One user's MCP client, whose every call names that user's own session."""

    user: str
    recording: RecordingClient

    async def call(self, tool: str, **args: object) -> str:
        """Call *tool* as this user's session and return its text."""
        caller = caller_for(f"{self.user}-session")
        return await self.recording.call(tool, _caller=caller, **args)


@dataclass
class _Rig:
    """A daemon, and the MCP servers of two users that reach it."""

    base: Path
    daemon: BiffDaemon
    run_dir: RunDir
    resolver: _OneRepo
    asked: list[str] = field(default_factory=list[str])
    stack: AsyncExitStack = field(default_factory=AsyncExitStack)
    states: dict[str, ServerState] = field(default_factory=dict[str, ServerState])
    connected: list[DaemonClient] = field(default_factory=list[DaemonClient])

    def link(self, user: str, settle: float = 5.0) -> McpLink:
        async def connect(identity: ClientIdentity) -> DaemonClient:
            client = await DaemonClient.connect(
                run_dir=self.run_dir, port=self.daemon.port, identity=identity
            )
            self.connected.append(client)
            return client

        return McpLink(
            user=user, cwd="/work/repo", connect=connect, settle_seconds=settle
        )

    async def client(
        self,
        user: str,
        link: McpLink | None = None,
        relay: Relay | None = None,
        *,
        dormant: bool = False,
    ) -> _Caller:
        """Return *user*'s MCP client, over a server that asks biffd for reads."""
        state = create_state(
            BiffConfig(user=user, repo_name=REPO),
            self.base,
            relay=relay,
            hostname="test-host",
            pwd="/test",
            dormant=dormant,
        )
        self.states[user] = state
        server = create_server(state)
        McpAssembly.answer_from(link or self.link(user), server, state)
        stamped = StampedClient(FastMCPTransport(server))
        await self.stack.enter_async_context(stamped)
        recording = RecordingClient(
            client=stamped, transcript=Transcript(title=""), user=user
        )
        return _Caller(user, recording)


@asynccontextmanager
async def _running(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    relay_factory: Callable[[ResolvedSession], Relay],
) -> AsyncGenerator[_Rig]:
    """A daemon over the relays *relay_factory* builds, counting what clients ask."""
    run_dir = RunDir(tmp_path / "run")
    resolver = _OneRepo(tmp_path / "relay")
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
    env = _Rig(
        base=tmp_path / "relay", daemon=daemon, run_dir=run_dir, resolver=resolver
    )
    original = DaemonClient.request_held

    async def counted(
        self: DaemonClient, method: str, **params: JsonValue
    ) -> HeldReply:
        env.asked.append(method)
        return await original(self, method, **params)

    monkeypatch.setattr(DaemonClient, "request_held", counted)
    try:
        yield env
    finally:
        await env.stack.aclose()
        await daemon.stop()


@pytest.fixture(autouse=True)
def _private_machine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    isolate_machine(monkeypatch, tmp_path / "machine")


@pytest.fixture
async def rig(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Rig]:
    async with _running(tmp_path, monkeypatch, _local) as env:
        yield env


async def test_every_tool_returns_its_golden_text_with_reads_served_by_biffd(
    rig: _Rig,
) -> None:
    clients = {user: await rig.client(user) for user in ("kai", "eric")}

    actual = [await clients[s.user].call(s.tool, **s.args) for s in STEPS]

    assert differences(STEPS, actual) == []


async def test_the_reads_went_to_biffd(rig: _Rig) -> None:
    kai = await rig.client("kai")
    for tool, args in (
        ("who", {}),
        ("finger", {"user": "kai"}),
        ("last", {}),
        ("read_messages", {}),
    ):
        await kai.call(tool, **args)

    assert set(rig.asked) == READS


async def test_the_tools_a_daemon_server_lists_are_the_ones_the_in_process_server_lists(
    rig: _Rig, tmp_path: Path
) -> None:
    config = BiffConfig(user="kai", repo_name=REPO)
    plain = create_server(create_state(config, tmp_path / "plain"))
    served_state = create_state(config, tmp_path / "served")
    served = create_server(served_state)
    McpAssembly.answer_from(rig.link("kai"), served, served_state)

    def listing(tools: Sequence[Tool]) -> dict[str, tuple[object, ...]]:
        return {t.name: (t.description, t.parameters, t.meta) for t in tools}

    assert listing(list(await served.list_tools())) == listing(
        list(await plain.list_tools())
    )


async def test_binding_a_session_starts_the_channel_feed_on_biffd(
    rig: _Rig, tmp_path: Path
) -> None:
    state = create_state(BiffConfig(user="kai", repo_name=REPO), tmp_path / "feed")
    in_process = state.emitter
    feed = McpAssembly.feed_channel_from(rig.link("kai"), state)

    state.bind(SessionRouting("s-fed"))

    assert state.emitter is not in_process  # the channel loop serves biffd's
    deadline = asyncio.get_running_loop().time() + 3.0
    while "s-fed" not in {s.session_id for s in rig.daemon.status().sessions}:
        assert asyncio.get_running_loop().time() < deadline, "the feed never attached"
        await asyncio.sleep(0.02)
    await feed.close()


async def test_activation_detach_closes_daemon_tool_connection(
    rig: _Rig, tmp_path: Path
) -> None:
    state = create_state(BiffConfig(user="kai", repo_name=REPO), tmp_path / "feed")
    link = rig.link("kai")
    McpAssembly.feed_channel_from(link, state)
    await link.ask("s-tools", "who")
    assert any(
        s.session_id == "s-tools" and s.attached for s in rig.daemon.status().sessions
    )

    assert state.activation_detached is not None
    await state.activation_detached()

    async with asyncio.timeout(3):
        while any(
            s.session_id == "s-tools" and s.attached
            for s in rig.daemon.status().sessions
        ):
            await asyncio.sleep(0.02)


async def test_channel_ack_asks_biffd(rig: _Rig, tmp_path: Path) -> None:
    state = create_state(BiffConfig(user="kai", repo_name=REPO), tmp_path / "ack")
    state.bind(SessionRouting("s-ack"))
    ack = DaemonChannelAck(create_server(state), state, rig.link("kai"))

    text = await ack.channel_ack("0" * 32)

    # biffd, not this process, holds the check: a local relay cannot carry one.
    assert "no NATS relay" in text


async def test_channel_ack_in_a_disabled_repository_asks_biffd_nothing(
    rig: _Rig, tmp_path: Path
) -> None:
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO), tmp_path / "ack", dormant=True
    )
    state.bind(SessionRouting("s-ack-dormant"))
    ack = DaemonChannelAck(create_server(state), state, rig.link("kai"))

    text = await ack.channel_ack("0" * 32)

    assert (text, rig.asked, rig.connected) == (DISABLED_NOTICE, [], [])


async def test_a_session_biffd_holds_shows_the_tty_name_biffd_gave_it(
    rig: _Rig, tmp_path: Path
) -> None:
    """The status line and the tool descriptions use biffd's name, not an empty one."""
    unread = tmp_path / "unread"
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        tmp_path / "named",
        unread_dir=unread,
        served_by_biffd=True,
    )
    server = create_server(state)
    link = rig.link("kai")
    McpAssembly.name_session_from(link, state)
    McpAssembly.answer_from(link, server, state)

    async with StampedClient(
        FastMCPTransport(server), caller=caller_for("s-named")
    ) as client:
        await client.call_tool("who", {})
        path = SessionRouting("s-named").unread_path(unread)
        deadline = asyncio.get_running_loop().time() + 5.0
        while (shown := read_session_unread(path)) is None or not shown.tty_name:
            assert asyncio.get_running_loop().time() < deadline, "no tty name shown"
            await asyncio.sleep(0.02)

    assert (shown.tty_name.startswith("tty"), get_tty_name() == shown.tty_name) == (
        True,
        True,
    )


class _Tripwire:
    """A relay stand-in that records every attribute anything reaches for."""

    def __init__(self) -> None:
        self.touched: list[str] = []

    def __getattr__(self, name: str) -> object:
        self.touched.append(name)
        raise AttributeError(name)


async def _refuses(identity: ClientIdentity) -> DaemonClient:
    del identity
    raise DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's")


async def _down(identity: ClientIdentity) -> DaemonClient:
    del identity
    msg = "biffd is not running"
    raise DaemonUnreachableError(msg)


@pytest.mark.parametrize(
    ("how", "opened"),
    [("refused", False), ("down", False), ("accepted", True)],
)
async def test_the_poller_reaches_the_relay_only_after_biffd_accepted_a_hello(
    rig: _Rig, tmp_path: Path, how: str, opened: bool
) -> None:
    """Credentials go only to the relay biffd was seeded with: after it agreed."""
    wire = _Tripwire()
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        tmp_path / "gated",
        relay=cast("Relay", wire),
        unread_dir=tmp_path / "unread-gated",
        served_by_biffd=True,
    )
    server = create_server(state)
    link = {
        "refused": McpLink(user="kai", cwd="/w", connect=_refuses, settle_seconds=0.1),
        "down": McpLink(user="kai", cwd="/w", connect=_down, settle_seconds=0.1),
        "accepted": rig.link("kai"),
    }[how]
    McpAssembly.name_session_from(link, state)
    McpAssembly.answer_from(link, server, state)

    async with StampedClient(
        FastMCPTransport(server), caller=caller_for("s-gated")
    ) as client:
        with suppress(ToolError):  # a refused or absent biffd fails the tool itself
            await client.call_tool("who", {})
        await asyncio.sleep(0)

    assert bool(wire.touched) is opened


async def test_a_wall_posted_before_a_session_attaches_reaches_its_status_file(
    rig: _Rig, tmp_path: Path
) -> None:
    poster = await rig.client("eric")
    await poster.call("wall", message="release at noon", duration="1h")
    unread = tmp_path / "unread-wall"
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        rig.base,
        unread_dir=unread,
        served_by_biffd=True,
    )
    server = create_server(state)
    link = rig.link("kai")
    McpAssembly.name_session_from(link, state)
    McpAssembly.answer_from(link, server, state)

    async with StampedClient(
        FastMCPTransport(server), caller=caller_for("s-wall")
    ) as client:
        await client.call_tool("who", {})
        path = SessionRouting("s-wall").unread_path(unread)
        deadline = asyncio.get_running_loop().time() + 5.0
        while not (
            (shown := read_session_unread(path))
            and any("release at noon" in i.text for i in shown.display_items)
        ):
            assert asyncio.get_running_loop().time() < deadline, "no wall shown"
            await asyncio.sleep(0.02)


async def test_mail_stays_unread_until_the_tool_has_returned_it(rig: _Rig) -> None:
    sender = await rig.client("eric")
    reader = await rig.client("kai")
    await reader.call("tty", name="kaitty")
    await sender.call("write", to="kai:kaitty", message="hello")

    first = await reader.call("read_messages")
    second = await reader.call("read_messages")

    assert ("hello" in first, second) == (True, "No new messages.")


async def test_a_confirmation_biffd_never_gets_leaves_the_mail_for_the_next_read(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    sender = await rig.client("eric")
    reader = await rig.client("kai")
    await reader.call("tty", name="kaitty")
    await sender.call("write", to="kai:kaitty", message="hello")

    async def lost(_self: object) -> None:
        msg = "the connection dropped before the confirmation"
        raise ConnectionError(msg)

    with monkeypatch.context() as patch:
        from biff.client.held_reply import HeldReply

        patch.setattr(HeldReply, "confirm", lost)
        first = await reader.call("read_messages")
        second = await reader.call("read_messages")

    assert ("hello" in first, "hello" in second) == (True, True)


async def test_a_lost_connection_is_opened_again_and_the_read_repeated(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai")
    await kai.call("who")
    for client in rig.connected:
        await client.close()

    assert "kai:" in await kai.call("who")


async def test_with_no_daemon_a_read_is_a_tool_error_that_names_the_cause(
    rig: _Rig,
) -> None:
    async def refused(_identity: ClientIdentity) -> DaemonClient:
        msg = "biffd is not installed. Run: biff install"
        raise DaemonUnreachableError(msg)

    kai = await rig.client(
        "kai", McpLink(user="kai", cwd="/work/repo", connect=refused)
    )

    with pytest.raises(ToolError, match=r"biffd is not installed\. Run: biff install"):
        await kai.call("who")


@pytest.mark.parametrize(
    ("now", "login", "rank"),
    [
        pytest.param(
            datetime(2026, 12, 1, 9, 15, tzinfo=UTC), "Tue Dec 01 09:15", 0, id="after"
        ),
        pytest.param(
            datetime(2026, 1, 5, 7, 0, tzinfo=UTC), "Mon Jan 05 07:00", 2, id="before"
        ),
    ],
)
async def test_last_prints_the_table_the_in_process_server_prints(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    now: datetime,
    login: str,
    rank: int,
) -> None:
    """Session history through biffd, over a relay that keeps it, under two clocks."""
    key = SessionRouting("kai-session").session_key("kai")
    history = HistoryRelay(tmp_path / "relay", own_key=key, clock=now)
    async with _running(tmp_path, monkeypatch, lambda _resolved: history) as rig:
        kai = await rig.client("kai", relay=history)
        await kai.call("who")
        await history.seed_other_sessions()

        text = await kai.call("last")

    assert text == last_table(login, rank)


async def test_mail_in_a_reply_that_never_got_out_is_served_again(rig: _Rig) -> None:
    """The process died after the tool returned and before the client had the text."""
    writer = await rig.client("eric")
    link = rig.link("kai")
    reader = await rig.client("kai", link=link)
    await reader.call("tty", name="kaitty")
    await writer.call("write", to="kai:kaitty", message="hello")
    first = await reader.call("read_messages")

    await link.close()
    again = await (await rig.client("kai")).call("read_messages")

    assert ("hello" in first, "hello" in again) == (True, True)


async def test_mail_is_confirmed_once_the_process_has_outlived_the_reply(
    rig: _Rig,
) -> None:
    writer = await rig.client("eric")
    reader = await rig.client("kai", link=rig.link("kai", settle=0.05))
    await reader.call("tty", name="kaitty")
    await writer.call("write", to="kai:kaitty", message="hello")
    await reader.call("read_messages")

    await asyncio.sleep(0.4)
    again = await (await rig.client("kai")).call("read_messages")

    assert again == "No new messages."


async def test_activation_detach_preserves_a_pending_read_ack(rig: _Rig) -> None:
    writer = await rig.client("eric")
    link = rig.link("kai", settle=1.0)
    reader = await rig.client("kai", link=link)
    feed = McpAssembly.feed_channel_from(link, rig.states["kai"])
    await reader.call("tty", name="kaitty")
    await writer.call("write", to="kai:kaitty", message="hello")
    assert "hello" in await reader.call("read_messages")

    await feed.unbind()

    again = await (await rig.client("kai")).call("read_messages")
    assert again == "No new messages."


async def test_a_malformed_finger_address_fails_as_it_does_in_process(
    rig: _Rig, tmp_path: Path
) -> None:
    served = await rig.client("kai")
    plain = _Caller("kai", await _plain(tmp_path, rig.stack))
    with pytest.raises(ToolError) as want:
        await plain.call("finger", user="kai:")

    with pytest.raises(ToolError) as got:
        await served.call("finger", user="kai:")

    assert str(got.value) == str(want.value)


async def test_reading_mail_counts_as_activity_and_an_empty_read_does_not(
    rig: _Rig,
) -> None:
    key = SessionRouting("kai-session").session_key("kai")
    relay = LocalRelay(rig.base)
    writer = await rig.client("eric")
    reader = await rig.client("kai")
    await reader.call("tty", name="kaitty")

    async def last_tool_at() -> datetime:
        row = await relay.get_session(key)
        assert row is not None
        return row.last_tool_at

    start = await last_tool_at()
    await asyncio.sleep(0.05)
    await reader.call("read_messages")
    after_empty = await last_tool_at()
    await writer.call("write", to="kai:kaitty", message="hello")
    await asyncio.sleep(0.05)
    await reader.call("read_messages")
    after_mail = await last_tool_at()

    assert (after_empty == start, after_mail > start) == (True, True)


async def test_moving_to_another_session_drops_the_old_connection(rig: _Rig) -> None:
    link = rig.link("kai")
    await link.ask("old-session", "who")

    await link.ask("new-session", "who")

    with pytest.raises(ConnectionLostError):
        await rig.connected[0].request("who")


async def test_a_session_biffd_holds_on_another_relay_says_how_to_let_it_go(
    rig: _Rig,
) -> None:
    link = rig.link("kai")
    first = await rig.client("kai", link=link)
    await first.call("who")
    await link.close()
    rig.resolver.moved = True
    resumed = await rig.client("kai")

    with pytest.raises(ToolError, match=r"biff daemon restart"):
        await resumed.call("who")


async def _plain(tmp_path: Path, stack: AsyncExitStack) -> RecordingClient:
    """An in-process server's client, over a relay of its own."""
    state = create_state(
        BiffConfig(user="kai", repo_name=REPO),
        tmp_path / "plain",
        hostname="test-host",
        pwd="/test",
    )
    stamped = StampedClient(FastMCPTransport(create_server(state)))
    await stack.enter_async_context(stamped)
    return RecordingClient(client=stamped, transcript=Transcript(title=""))


async def test_a_write_goes_to_biffd_and_an_empty_address_is_answered_in_text(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai")

    sent = await kai.call("write", to="eric", message="hi")
    empty = await kai.call("write", to="", message="hi")

    assert (sent, empty, rig.asked.count("write")) == (
        "Message sent to eric.",
        "Empty user: give a user or user:tty to write to.",
        2,
    )


async def test_a_plan_goes_to_biffd_and_its_marker_is_written_here(rig: _Rig) -> None:
    kai = await rig.client("kai")
    root = get_repo_common_root()

    await kai.call("plan", message="mine")

    assert (rig.asked.count("plan"), read_plan_marker(root, "kai-session")) == (
        1,
        "mine",
    )


async def test_an_auto_plan_that_keeps_the_manual_one_rewrites_the_marker(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai")
    root = get_repo_common_root()
    await kai.call("plan", message="mine")
    clear_plan_marker(root, "kai-session")

    text = await kai.call("plan", message="from a hook", source="auto")

    assert (text, read_plan_marker(root, "kai-session")) == (
        "Plan unchanged (manual):\n   mine",
        "mine",
    )


async def test_a_tty_name_is_claimed_by_biffd_and_kept_here_for_the_hints(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai")

    text = await kai.call("tty", name="kaitty")

    assert (text, rig.asked.count("tty"), get_tty_name()) == (
        "TTY: kaitty",
        1,
        "kaitty",
    )


async def test_mesg_goes_to_biffd(rig: _Rig) -> None:
    kai = await rig.client("kai")

    off = await kai.call("mesg", enabled=False)
    on = await kai.call("mesg", enabled=True)

    assert (off, on, rig.asked.count("mesg")) == ("is n", "is y", 2)


async def test_a_wall_goes_to_biffd_and_its_marker_is_kept_here(rig: _Rig) -> None:
    kai = await rig.client("kai")
    root = str(Path())  # the server state's common root, as built here

    await kai.call("wall", message="freeze", duration="1h")
    posted = read_wall_marker(root)
    await kai.call("wall", clear=True)

    assert (rig.asked.count("wall"), posted, read_wall_marker(root)) == (
        2,
        "freeze",
        None,
    )


async def test_a_wall_aimed_at_one_visible_repository_is_posted(rig: _Rig) -> None:
    kai = await rig.client("kai")

    text = await kai.call("wall", message="freeze", duration="1h", repo=REPO)

    assert text.startswith("Wall posted (")


async def test_a_relay_set_only_in_this_process_is_refused_by_name(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_RELAY_URL", "nats://elsewhere:4222")
    kai = await rig.client("kai")

    with pytest.raises(ToolError, match="BIFF_RELAY_URL") as caught:
        await kai.call("who")

    # Loud and actionable: biffd names what it was started with and the way out.
    assert "must equal biffd's" in str(caught.value)
    assert "Set the same environment here" in str(caught.value)


class _CountingRelay(LocalRelay):
    """A local relay that counts requests, as the NATS relay does."""

    total_attempts = 5
    total_timeouts = 1


async def test_the_poll_status_carries_the_counters_of_the_relay_biffd_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def counting(resolved: ResolvedSession) -> Relay:
        return _CountingRelay(resolved.data_dir)

    async with _running(tmp_path, monkeypatch, counting) as rig:
        kai = await rig.client("kai")

        text = await kai.call("get_poll_status")

    assert text == (
        "Polling: active, interval=2s (2s)\n"
        "NATS relay: 1 timeout(s) / 5 request(s) since server start"
    )


async def test_the_poll_status_says_when_biffd_cannot_be_asked(rig: _Rig) -> None:
    async def refused(_identity: ClientIdentity) -> DaemonClient:
        msg = "biffd is not installed. Run: biff install"
        raise DaemonUnreachableError(msg)

    kai = await rig.client(
        "kai", McpLink(user="kai", cwd="/work/repo", connect=refused)
    )

    text = await kai.call("get_poll_status")

    assert text == (
        "Polling: active, interval=2s (2s)\n"
        "biffd: biffd is not installed. Run: biff install"
    )


@asynccontextmanager
async def _talking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[tuple[_Rig, _Caller, _Caller]]:
    """A daemon whose relay carries talk, and two named users on it."""
    bus = TalkBus()

    def build(resolved: ResolvedSession) -> Relay:
        return TalkBusRelay(resolved.data_dir, bus)

    async with _running(tmp_path, monkeypatch, build) as rig:
        kai, eric = await rig.client("kai"), await rig.client("eric")
        await kai.call("tty", name="kaitty")
        await eric.call("tty", name="erictty")
        yield rig, kai, eric


async def test_a_conversation_runs_through_biffd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _talking(tmp_path, monkeypatch) as (rig, kai, eric):
        await eric.call("talk", to="kai:kaitty", message="hello?")
        invite = await kai.call("talk_listen", timeout=3)
        accepted = await kai.call("talk", to="eric:erictty", message="hi")
        reply = await eric.call("talk_listen", timeout=3)
        ended = await kai.call("talk_end")

    assert ("wants to talk" in invite, "hi" in reply) == (True, True)
    assert (ended, {"talk", "talk_read", "talk_end"} <= set(rig.asked)) == (
        "Talk session with eric ended.",
        True,
    )
    assert accepted


async def test_listening_with_nothing_to_hear_times_out_with_the_notice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _talking(tmp_path, monkeypatch) as (_rig, kai, _eric):
        started = asyncio.get_running_loop().time()

        text = await kai.call("talk_listen", timeout=1)
        waited = asyncio.get_running_loop().time() - started

    assert (text, 0.8 < waited < 3.0) == ("No pending talk activity.", True)


async def test_a_mesg_biffd_never_got_is_not_taken_as_set_here(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    flags: list[bool] = []

    def record(*, enabled: bool) -> None:
        flags.append(enabled)

    monkeypatch.setattr("biff.server.daemon_write_tools.set_biff_enabled", record)

    async def refused(_identity: ClientIdentity) -> DaemonClient:
        msg = "biffd is not installed. Run: biff install"
        raise DaemonUnreachableError(msg)

    kai = await rig.client(
        "kai", McpLink(user="kai", cwd="/work/repo", connect=refused)
    )

    with pytest.raises(ToolError):
        await kai.call("mesg", enabled=False)

    assert flags == []


class _HeartbeatDown(LocalRelay):
    """A local relay whose presence heartbeat is refused once told to be."""

    down = False

    async def heartbeat(self, session_key: str, at: datetime | None = None) -> None:
        if _HeartbeatDown.down:
            msg = "presence is unreachable"
            raise ConnectionError(msg)
        await super().heartbeat(session_key, at)


async def test_a_presence_stamp_biffd_cannot_make_does_not_stop_the_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def build(resolved: ResolvedSession) -> Relay:
        return _HeartbeatDown(resolved.data_dir)

    async with _running(tmp_path, monkeypatch, build) as rig:
        kai = await rig.client("kai")
        await kai.call("who")
        _HeartbeatDown.down = True

        text = await kai.call("who")

    assert "kai" in text


async def test_a_wall_that_landed_but_failed_is_shown_as_the_relay_holds_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _WallRefused(LocalRelay):
        refusing = False

        async def set_wall(self, wall: WallPost | None) -> None:
            await super().set_wall(wall)
            if _WallRefused.refusing:
                msg = "relay answered too late"
                raise ConnectionError(msg)

    def build(resolved: ResolvedSession) -> Relay:
        return _WallRefused(resolved.data_dir)

    async with _running(tmp_path, monkeypatch, build) as rig:
        kai = await rig.client("kai")
        root = str(Path())
        await kai.call("wall", message="first", duration="1h")
        _WallRefused.refusing = True

        with pytest.raises(ToolError, match="relay answered too late"):
            await kai.call("wall", message="second", duration="1h")

    assert read_wall_marker(root) == "second"


async def test_a_clear_that_landed_here_but_failed_elsewhere_clears_the_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _ClearRefused(LocalRelay):
        refusing = False

        async def set_wall(self, wall: WallPost | None) -> None:
            await super().set_wall(wall)
            if _ClearRefused.refusing:
                msg = "a peer repo refused"
                raise ConnectionError(msg)

    def build(resolved: ResolvedSession) -> Relay:
        return _ClearRefused(resolved.data_dir)

    async with _running(tmp_path, monkeypatch, build) as rig:
        kai = await rig.client("kai")
        root = str(Path())
        await kai.call("wall", message="first", duration="1h")
        _ClearRefused.refusing = True

        with pytest.raises(ToolError, match="a peer repo refused"):
            await kai.call("wall", clear=True)

    assert read_wall_marker(root) is None


async def test_a_write_that_never_left_does_not_claim_it_may_have_been_delivered(
    rig: _Rig,
) -> None:
    async def hello_refused(_identity: ClientIdentity) -> DaemonClient:
        msg = "biffd closed the connection during the hello"
        raise ConnectionLostError(msg)

    kai = await rig.client(
        "kai", McpLink(user="kai", cwd="/work/repo", connect=hello_refused)
    )

    with pytest.raises(ToolError) as refused:
        await kai.call("write", to="eric", message="hi")

    assert "closed the connection during the hello" in str(refused.value)
    assert "may have been carried out" not in str(refused.value)


def _first_hello_dropped(rig: _Rig) -> tuple[McpLink, list[int]]:
    """A link whose first handshake fails and whose later ones succeed."""
    attempts: list[int] = []

    async def connect(identity: ClientIdentity) -> DaemonClient:
        attempts.append(1)
        if len(attempts) == 1:
            msg = "biffd closed the connection during the hello"
            raise ConnectionLostError(msg)
        client = await DaemonClient.connect(
            run_dir=rig.run_dir, port=rig.daemon.port, identity=identity
        )
        rig.connected.append(client)
        return client

    return McpLink(user="kai", cwd="/work/repo", connect=connect), attempts


async def test_a_read_is_asked_again_after_a_handshake_that_dropped(rig: _Rig) -> None:
    link, attempts = _first_hello_dropped(rig)
    kai = await rig.client("kai", link)

    text = await kai.call("who")

    assert ("kai" in text, len(attempts)) == (True, 2)


async def test_a_write_is_not_asked_again_after_a_handshake_that_dropped(
    rig: _Rig,
) -> None:
    link, attempts = _first_hello_dropped(rig)
    kai = await rig.client("kai", link)

    with pytest.raises(ToolError, match="closed the connection during the hello"):
        await kai.call("write", to="eric", message="hi")

    assert attempts == [1]


async def test_a_write_whose_reply_was_lost_is_not_sent_again(
    rig: _Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """biffd may have delivered it; repeating it would be a second message."""
    delivered = DaemonClient.request_held
    losses: list[str] = []

    async def losing(self: DaemonClient, method: str, **params: JsonValue) -> HeldReply:
        held = await delivered(self, method, **params)
        if method == "write" and not losses:
            losses.append(method)
            msg = "biffd closed the connection"
            raise ConnectionLostError(msg)
        return held

    monkeypatch.setattr(DaemonClient, "request_held", losing)
    writer = await rig.client("eric")
    reader = await rig.client("kai")
    await reader.call("tty", name="kaitty")

    with pytest.raises(ToolError, match="may have been carried out"):
        await writer.call("write", to="kai:kaitty", message="once")
    heard = await reader.call("read_messages")

    assert heard.count("once") == 1


async def test_a_disabled_repository_is_not_announced_by_the_poll_status(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai", dormant=True)

    text = await kai.call("get_poll_status")

    assert (text, rig.asked) == ("Polling: active, interval=2s (2s)", [])


def _invite(state: ServerState, sender: str) -> None:
    """Make *state*'s own subscription hold an invite from *sender*."""
    state.talk.receive(
        {
            "type": "invite",
            "from": sender,
            "from_tty": f"{sender}tty",
            "from_key": f"{sender}:key1",
            "to_key": state.session_key,
            "body": "",
        }
    )


async def test_an_invite_only_this_process_heard_is_not_lost_to_a_quiet_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _talking(tmp_path, monkeypatch) as (rig, kai, _eric):
        _invite(rig.states["kai"], "eric")

        text = await kai.call("talk_read")

    assert "eric wants to talk" in text


async def test_talking_to_someone_answers_the_invite_this_process_held_from_them(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _talking(tmp_path, monkeypatch) as (rig, kai, _eric):
        _invite(rig.states["kai"], "eric")
        rig.states["kai"].talk.absorb_idle_invites()

        await kai.call("talk", to="eric:erictty")

    assert rig.states["kai"].talk.pending_invites == {}


async def test_a_bare_acceptance_ends_the_wait_of_the_one_who_invited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _talking(tmp_path, monkeypatch) as (_rig, kai, eric):
        await kai.call("talk", to="eric:erictty")
        await eric.call("talk_read")
        loop = asyncio.get_running_loop()
        started = loop.time()
        listening = asyncio.create_task(kai.call("talk_listen", timeout=5))
        await asyncio.sleep(0.3)

        await eric.call("talk", to="kai:kaitty")
        await listening
        waited = loop.time() - started

    assert waited < 3.0


async def test_a_wall_refused_before_it_reached_a_repo_keeps_the_marker_for_the_rest(
    rig: _Rig,
) -> None:
    kai = await rig.client("kai")
    root = str(Path())
    write_wall_marker(root, "elsewhere", datetime.now(UTC) + timedelta(hours=1))

    await kai.call("wall", message="x", repo="nope/none")

    assert read_wall_marker(root) == "elsewhere"
