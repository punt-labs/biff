"""Build one FastMCP server per admitted transport, with fixed tool descriptions."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

import anyio
from fastmcp.exceptions import ToolError
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from biff.client.caller_identity import CallerIdentity
from biff.client.errors import DaemonError
from biff.daemon.mcp.connection import LocalConnection
from biff.daemon.mcp.settings import RepositorySettings
from biff.mcp.caller_middleware import CallerIdentityMiddleware
from biff.mcp.caller_policy import CallerPolicy
from biff.mcp.channel_check import ChannelCheck
from biff.mcp.channel_handshake import PASSIVE_MARKER
from biff.mcp.channel_instructions import INSTRUCTIONS
from biff.mcp.channel_server import ChannelServer
from biff.mcp.checkout import Checkout
from biff.mcp.daemon_calls import DaemonCalls
from biff.mcp.daemon_channel import DaemonChannelFeed
from biff.mcp.daemon_channel_tools import DaemonChannelAck
from biff.mcp.daemon_talk_tools import DaemonTalkTools
from biff.mcp.daemon_tools import DaemonReadTools
from biff.mcp.daemon_write_tools import DaemonWriteTools
from biff.mcp.mcp_link import McpLink, Reply
from biff.mcp.server_instructions import SERVER_INSTRUCTIONS
from biff.wire._stdlib import effective_marker
from biff.wire.git_repo import get_repo_common_root
from biff.wire.session_routing import SessionRouting

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Coroutine

    from pydantic import JsonValue

    from biff.client.held_reply import HeldReply
    from biff.client.identity import ClientIdentity
    from biff.daemon.mcp.http_lease import HttpLeases
    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.relays import ResolvedSession
    from biff.mcp.channel_emitter import ChannelEmitter
    from biff.mcp.mcp_link import Action
    from biff.mcp.state import ServerState
    from biff.wire.frame_client import Hello
    from biff.wire.models import BiffConfig


class _Server[LifespanT](ChannelServer[LifespanT]):
    """Run the SDK transport with one authenticated caller per HTTP exchange."""

    def http_manager(self) -> StreamableHTTPSessionManager:
        return StreamableHTTPSessionManager(
            self._mcp_server, stateless=True, json_response=True
        )


@final
class _Binding:
    """Attach and detach the same socket as its checkout is enabled or disabled."""

    __slots__ = ("_attachment", "_channel", "_feed", "_host", "_link", "_lock")

    _attachment: Attachment | None
    _channel: bool
    _feed: DaemonChannelFeed
    _host: Host
    _link: McpLink
    _lock: asyncio.Lock

    def __new__(cls, host: Host, *, channel: bool) -> Self:
        self = super().__new__(cls)
        self._host = host
        self._channel = channel
        self._attachment = None
        self._lock = asyncio.Lock()
        self._link = McpLink(user="", cwd=host.hello.cwd, connect=self._connect)
        self._feed = DaemonChannelFeed(link=self._link, check=ChannelCheck())
        return self

    @property
    def link(self) -> McpLink:
        return self._link

    @property
    def emitter(self) -> ChannelEmitter:
        return self._feed.emitter

    async def status(self) -> str:
        """Report checkout activation and the mailbox attached to this connection."""
        activation = self._host.resolved.activation
        checkout = (
            "Biff checkout: not in a git repository."
            if activation is None
            else activation.status()
        )
        address = "not attached"
        held = self._attachment
        if held is not None and held.is_current and not self._host.ended.is_set():
            ctx = held.session.context
            address = (ctx.mailbox_address if ctx.tty_name else None) or "unavailable"
        return f"{checkout}\nBiff mailbox: {address}"

    async def _connect(self, identity: ClientIdentity) -> LocalConnection:
        host = self._host
        if self._attachment is None or identity.session_id != host.hello.session_id:
            msg = "no matching MCP attachment"
            raise ConnectionError(msg)
        return LocalConnection(host.core, self._attachment, host.ended)

    async def follow(self, checkout: Checkout) -> None:
        async with self._lock:
            if checkout.renewed():
                self._host.leases.disabled(checkout.repo_root)
                if self._attachment is not None:
                    await self.close()
                return
            if self._attachment is not None:
                return
            host = self._host
            core = host.core
            async with asyncio.timeout(core.attach_timeout):
                self._attachment = await core.sessions.open(
                    host.hello, host.resolved, core.pool, registration=host.registration
                )
            self._attachment.on_replaced(host.ended.set)
            self._attachment.on_ended(host.ended.set)
            if self._channel:
                self._feed.bind(SessionRouting(host.hello.session_id))

    async def confirm_previous(self) -> None:
        if not self._channel and self._attachment is not None:
            await self._host.leases.confirm(self._host.hello, self._attachment)

    def retain(self, checkout: Checkout) -> None:
        host = self._host
        attachment = self._attachment
        if attachment is None or host.ended.is_set() or not attachment.is_current:
            return
        if checkout.renewed():
            host.leases.disabled(checkout.repo_root)
            return
        host.leases.renew(
            host.hello, checkout.repo_root, attachment, host.receipt.pending
        )
        self._attachment = None

    async def close(self) -> None:
        with anyio.CancelScope(shield=True):
            try:
                await self._feed.close()
                await self._feed.emitter.reset()
                await self._link.close()
            finally:
                if self._attachment is not None:
                    self._host.core.sessions.release(self._attachment)
                    self._attachment = None


@dataclass(frozen=True, slots=True)
class _State:
    config: BiffConfig
    checkout: Checkout
    repo_common_root: Path
    bound_session_id: str
    binding: _Binding

    @property
    def emitter(self) -> ChannelEmitter:
        return self.binding.emitter

    @asynccontextmanager
    async def bind(self, caller: CallerIdentity) -> AsyncGenerator[None]:
        """Allow a stamp to identify a subagent within the admitted session."""
        if caller.session_id != self.bound_session_id:
            msg = "_caller session does not match X-Biff-Session"
            raise ToolError(msg)
        await self.binding.follow(self.checkout)
        await self.binding.confirm_previous()
        try:
            yield
        except BaseException:
            await self._refollow_after_failure()
            raise
        else:
            await self._refollow()

    async def _refollow(self) -> None:
        if self.checkout.off != self.checkout.renewed():
            await self.binding.follow(self.checkout)

    async def _refollow_after_failure(self) -> None:
        """Follow the checkout again without hiding the error already in flight.

        The next call opens with a follow of its own, so a failure here only
        delays the attachment.
        """
        try:
            await self._refollow()
        except Exception:
            logger.warning(
                "could not follow the checkout after a failed tool", exc_info=True
            )


@final
class _Receipt:
    """Hold the read without starting the stdio process's settlement timer."""

    __slots__ = ("_pending", "_sent")

    _pending: HeldReply | None
    _sent: bool

    def __new__(cls) -> Self:
        self = super().__new__(cls)
        self._pending = None
        self._sent = False
        return self

    @property
    def pending(self) -> HeldReply | None:
        return self._pending

    @property
    def sent(self) -> bool:
        return self._sent

    def completed(self) -> None:
        self._sent = True

    async def read(self, link: McpLink, session_id: str) -> Reply:
        connection = await link.open(session_id)
        try:
            held = await connection.request_held("read")
            reply = Reply.parse(held.result)
            self._pending = held
            return reply
        except DaemonError as exc:
            raise ToolError(str(exc)) from exc
        finally:
            await connection.close()


@dataclass(frozen=True, slots=True)
class _FixedOutput:
    """An arrival is a channel event. No mutable display belongs to the daemon."""

    calls: DaemonCalls
    link: McpLink
    receipt: _Receipt | None

    async def ask(self, method: str, **params: JsonValue) -> Reply:
        return await self.calls.ask(method, **params)

    async def read(self, then: Action) -> Reply:
        if self.receipt is not None:
            return await self.receipt.read(self.link, self.calls.session())
        return await self.calls.read(then)

    async def refresh(self) -> None:
        """Keep the tool list fixed."""

    def renamed(self, name: str) -> None:
        """Leave the new name in the session."""

    def run_later(self, work: Coroutine[object, object, None]) -> None:
        """Discard a deferred display refresh."""
        work.close()


@dataclass(frozen=True, slots=True)
class Host:
    """One proxy connection or stateless request, bound to its declared run."""

    core: DaemonCore
    hello: Hello
    resolved: ResolvedSession
    ended: asyncio.Event
    leases: HttpLeases
    receipt: _Receipt = field(default_factory=_Receipt)
    registration: str = field(default="", repr=False)

    def _server(
        self, state: _State, link: McpLink, *, channel: bool
    ) -> _Server[ServerState]:
        intro = SERVER_INSTRUCTIONS.partition(PASSIVE_MARKER)[0]
        server: _Server[ServerState] = _Server(
            "biff", instructions=intro + INSTRUCTIONS if channel else intro.rstrip()
        )
        policy = CallerPolicy(
            state.bind, CallerIdentity(state.bound_session_id, "main")
        )
        server.add_middleware(CallerIdentityMiddleware(policy, state.checkout.reserved))
        server.tool(name="status")(state.binding.status)
        settings = RepositorySettings(self.hello, self.resolved)
        server.tool(name="biff")(settings.biff)
        server.tool(name="biff_relay")(settings.biff_relay)
        server.tool(name="set_poll_interval")(settings.set_poll_interval)
        output = _FixedOutput(
            DaemonCalls(state, link), link, None if channel else self.receipt
        )
        DaemonReadTools(
            server, state, output, interval=settings.poll_interval
        ).register()
        for family in (DaemonWriteTools, DaemonTalkTools):
            family(server, state, output).register()
        if channel:
            server.attach_emitter(state.emitter)
            state.emitter.serve(server.channel_link)
            DaemonChannelAck(server, state, link).register()
        return server

    @asynccontextmanager
    async def serve(self, *, channel: bool) -> AsyncGenerator[_Server[ServerState]]:
        """Own the attachment until all handlers and the channel have stopped."""
        hello = self.hello
        root = self.resolved.repo_root
        checkout = Checkout.following(
            root, lambda: root is None or effective_marker(root)[0]
        )
        common = (
            await asyncio.to_thread(get_repo_common_root, hello.cwd) if root else ""
        )
        binding = _Binding(self, channel=channel)
        try:
            state = _State(
                self.resolved.config,
                checkout,
                Path(common or root or hello.cwd),
                hello.session_id,
                binding,
            )
            await binding.follow(checkout)
            yield self._server(state, binding.link, channel=channel)
            if not channel and self.receipt.sent:
                binding.retain(checkout)
        finally:
            await binding.close()

    @asynccontextmanager
    async def http(self) -> AsyncGenerator[StreamableHTTPSessionManager]:
        """Give the SDK a fresh lifespan for a stateless HTTP exchange."""
        async with self.serve(channel=False) as server:
            manager = server.http_manager()
            async with manager.run():
                yield manager
