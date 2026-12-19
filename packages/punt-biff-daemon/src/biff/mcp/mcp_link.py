"""The MCP server's connection to biffd: one session at a time, opened on first use."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from biff.client.connection_port import DaemonConnection
from biff.client.errors import ConnectionLostError, DaemonError
from biff.client.failures import FAILURES
from biff.client.identity import ClientIdentity
from biff.mcp.mcp_looks import McpLooks
from biff.wire.unloggable import UnloggableError
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.client.held_reply import HeldReply

__all__ = [
    "McpLink",
    "Reply",
]

logger = logging.getLogger(__name__)

type Connect = Callable[[ClientIdentity], Awaitable[DaemonConnection]]
type Action = Callable[[], Awaitable[None]]

SETTLE_SECONDS: Final = 5.0
"""How long a process must outlive a reply before its mail counts as delivered."""

_REPEATABLE: Final = frozenset({"who", "finger", "last", "status", "read", "talk_read"})
"""The requests that are safe to send again after a connection was lost.

Any other may already have been carried out: a repeated ``write`` is a second
message, a repeated ``wall`` a second post.
"""

_UNREADABLE: Final = (
    "biffd sent a reply this biff mcp cannot read; run: biff daemon restart"
)


class UncertainRequestError(ConnectionError):
    """The connection was lost with a request in flight that is not safe to repeat."""


@final
class Reply(BaseModel):
    """A command's result: its text and data, whether it failed, and mail left.

    biffd sends ``data``, ``error`` and ``text`` with every result, and
    nothing else but ``more``; a result that differs is refused, not guessed at.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    text: str
    data: JsonValue
    error: bool
    more: int = 0
    """Mail left after a ``read``; biffd leaves it out when none is left."""

    @classmethod
    def parse(cls, raw: JsonValue) -> Self:
        """Return *raw* as a reply.

        Raises:
            UnreadableReplyError: *raw* lacks a field biffd always sends, or
                carries one it never sends.
        """
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            raise UnreadableReplyError(_UNREADABLE) from exc


@final
@dataclass(frozen=True)
class _Pending:
    """A ``read`` whose mail biffd still counts unread, and what follows its release."""

    held: HeldReply
    then: Action
    timer: asyncio.Task[None]


@final
class MailSettlement:
    """Holds each session's read mail until a timer or the next request confirms it.

    The tool's text reaches the client some time after the tool returns, and
    nothing here can see that happen, so biffd is told the mail was delivered
    only when the process has outlived the reply by ``settle_seconds`` or the
    session makes its next request.
    """

    __slots__ = ("_pending", "_settle_seconds", "_timers")

    _settle_seconds: float
    _pending: dict[str, _Pending]
    _timers: set[asyncio.Task[None]]

    def __new__(cls, settle_seconds: float) -> Self:
        """Settle a read *settle_seconds* after it was served."""
        self = super().__new__(cls)
        self._settle_seconds = settle_seconds
        self._pending = {}
        self._timers = set()
        return self

    def hold(self, session_id: str, held: HeldReply, then: Action) -> None:
        """Keep *held* unconfirmed for *session_id*; *then* runs once it is."""
        timer = asyncio.create_task(self._settle_later(session_id))
        self._timers.add(timer)
        timer.add_done_callback(self._timers.discard)
        self._pending[session_id] = _Pending(held, then, timer)

    async def settle(self, session_id: str) -> None:
        """Confirm the mail *session_id* last read, then run what follows."""
        pending = self._pending.pop(session_id, None)
        if pending is None:
            return
        if pending.timer is not asyncio.current_task():
            pending.timer.cancel()
        try:
            await pending.held.confirm()
            await pending.then()
        except (*FAILURES, DaemonError) as exc:
            # biffd's message can name another user: say only why.
            logger.warning(
                "mail read is not confirmed to biffd yet: %s",
                UnloggableError.loggable(exc),
                exc_info=UnloggableError.traceable(exc),
            )

    async def close(self, *, settle_reads: bool) -> None:
        """Drop what is pending; with *settle_reads*, let the running timers end."""
        if settle_reads:
            await asyncio.gather(*self._timers, return_exceptions=True)
        for pending in self._pending.values():
            pending.timer.cancel()
        self._pending.clear()

    async def _settle_later(self, session_id: str) -> None:
        await asyncio.sleep(self._settle_seconds)
        await self.settle(session_id)


@final
class McpLink:
    """Asks biffd on behalf of the one session a ``biff mcp`` process serves.

    The connection is opened at the first request, starting biffd when it is
    down, and kept.  One that was lost is opened again, and a request that is
    safe to repeat (a look, or a ``read``, which only holds its mail until it is
    confirmed) is sent again; any other fails, because biffd may have carried it
    out.  A request for another session (``/clear`` or a resume gave the
    process a new one) settles and closes the old connection first.  This
    process holds no relay connection for what it asks here.

    **Mail is confirmed late.**  The tool's text reaches the client some time
    after the tool returns, and nothing here can see that happen, so biffd is
    told the mail was delivered only when the process has outlived the reply by
    ``settle_seconds`` (a failed send ends the process well before that) or the
    session makes its next request.  A process that dies in between leaves the
    mail unread, and the next read serves it again.
    """

    __slots__ = (
        "_clients",
        "_connect",
        "_cwd",
        "_lock",
        "_looks",
        "_settlement",
        "_user",
    )

    _user: str
    _cwd: str
    _connect: Connect
    _clients: dict[str, DaemonConnection]
    _looks: McpLooks
    _settlement: MailSettlement
    _lock: asyncio.Lock

    def __new__(
        cls,
        *,
        user: str,
        cwd: str,
        connect: Connect,
        settle_seconds: float = SETTLE_SECONDS,
    ) -> Self:
        """Link the sessions of *user*, working in *cwd*, through *connect*."""
        self = super().__new__(cls)
        self._user = user
        self._cwd = cwd
        self._connect = connect
        self._clients = {}
        self._looks = McpLooks(self.open)
        self._settlement = MailSettlement(settle_seconds)
        self._lock = asyncio.Lock()
        return self

    async def open(self, session_id: str) -> DaemonConnection:
        """Open a connection of its own to *session_id*, which the caller closes.

        It attaches to the session beside the connection the tools use, so a
        subscription on it disturbs neither.

        Raises:
            ConnectionError: biffd is absent, cannot start, or the hello failed.
            DaemonError: biffd refused the hello.
        """
        return await self._connect(
            ClientIdentity(
                client="mcp", session_id=session_id, cwd=self._cwd, user=self._user
            )
        )

    async def ask(self, session_id: str, method: str, **params: JsonValue) -> Reply:
        """Run *method* for *session_id* and return its reply.

        Raises:
            ConnectionError: biffd is absent, cannot start, or sent a reply this
                server cannot read.
            DaemonError: biffd refused the request.
        """
        await self._settlement.settle(session_id)
        held = await self._request(session_id, method, params)
        await held.confirm()
        return Reply.parse(held.result)

    async def look(self, session_id: str, method: str, **params: JsonValue) -> Reply:
        """Run the read-only *method* on a connection that settles no mail.

        biffd counts mail read at the session's next request, so a look made on
        the connection the tools use would confirm a read the process may still
        lose.  This one has a connection of its own, attached beside the others.

        Raises:
            ConnectionError: biffd is absent, cannot start, or sent a reply this
                server cannot read.
            DaemonError: biffd refused the request.
        """
        return Reply.parse(await self._looks.look(session_id, method, **params))

    async def release(self, *, keep: str) -> None:
        """Close the looking connections of every session but *keep*."""
        await self._looks.release(keep=keep)

    async def read(self, session_id: str, then: Action) -> Reply:
        """Read *session_id*'s mail; it counts delivered later (see the class).

        *then* runs once the mail has been confirmed.

        Raises:
            ConnectionError: biffd is absent, cannot start, or sent a reply this
                server cannot read.
            DaemonError: biffd refused the request.
        """
        await self._settlement.settle(session_id)
        held = await self._request(session_id, "read", {})
        reply = Reply.parse(held.result)
        self._settlement.hold(session_id, held, then)
        return reply

    async def delivered(self, session_id: str) -> None:
        """Confirm a read after the HTTP transport wrote its response."""
        await self._settlement.settle(session_id)

    async def close(self, *, settle_reads: bool = False) -> None:
        """Close every connection; on live detach, let pending reads settle.

        biffd detaches the sessions and keeps them.
        """
        await self._settlement.close(settle_reads=settle_reads)
        clients, self._clients = list(self._clients.values()), {}
        await self._looks.close()
        await asyncio.gather(*(c.close() for c in clients), return_exceptions=True)

    async def _request(
        self, session_id: str, method: str, params: dict[str, JsonValue]
    ) -> HeldReply:
        try:
            client = await self._client(session_id)
        except ConnectionLostError:
            # The handshake dropped: nothing was sent, so a look may be asked
            # again; anything else reports the handshake's own diagnostic.
            if method not in _REPEATABLE:
                raise
            logger.info("the handshake with biffd dropped; opening it again")
            client = await self._client(session_id)
        try:
            return await client.request_held(method, **params)
        except ConnectionLostError as exc:
            self._clients.pop(session_id, None)
            if method not in _REPEATABLE:
                msg = (
                    f"the connection to biffd was lost while {method} was in flight; "
                    "it may have been carried out, so check before sending it again"
                )
                raise UncertainRequestError(msg) from exc
            logger.info("connection to biffd lost; opening it again")
            return await (await self._client(session_id)).request_held(method, **params)

    async def _client(self, session_id: str) -> DaemonConnection:
        async with self._lock:
            for other in [sid for sid in self._clients if sid != session_id]:
                await self._settlement.settle(other)
                await self._clients.pop(other).close()
            held = self._clients.get(session_id)
            if held is None:
                identity = ClientIdentity(
                    client="mcp",
                    session_id=session_id,
                    cwd=self._cwd,
                    user=self._user,
                )
                held = await self._connect(identity)
                self._clients[session_id] = held
            return held
