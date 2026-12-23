"""One WebSocket connection: authenticate, bind to a session, serve its frames."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from secrets import token_urlsafe
from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import ConnectionClosed

from biff.daemon.domain.refusal import HandshakeRefusedError
from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.handshake import ServerHandshake
from biff.daemon.operations.request_answerer import REPLACED_REASON, RequestAnswerer
from biff.daemon.operations.subscribing import ArrivalSubscriber
from biff.daemon.operations.wire import INTERNAL_ERROR, POLICY_VIOLATION, Wire
from biff.wire.frame_base import PROTOCOL_VERSION
from biff.wire.frame_client import Subscribe
from biff.wire.frame_reply import ErrorCode
from biff.wire.frames import FrameError, Frames

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Socket
    from biff.wire.frame_client import Hello, Request
    from biff.wire.frames import AnyFrame

__all__ = ["ConnectionHandler"]

logger = logging.getLogger(__name__)

_ENDED_REASON = "session ended"
_MAX_SOCKET_QUERIES = 16


@final
class _RootQueries:
    """Reserve IDs in receive order and bound the work owned by one socket."""

    __slots__ = ("_answerer", "_last", "_running", "_wire")
    _answerer: RequestAnswerer
    _wire: Wire
    _last: int
    _running: set[asyncio.Task[None]]

    def __new__(cls, wire: Wire, answerer: RequestAnswerer) -> Self:
        self = super().__new__(cls)
        self._wire = wire
        self._answerer = answerer
        self._last = 0
        self._running = set()
        return self

    async def dispatch(self, frame: AnyFrame) -> bool:
        if frame.type == "request":
            return await self._start(frame)
        if frame.type == "ack":
            if await self._answerer.confirm(frame):
                return True
            reason = "acknowledgement failed; reconnect and read again"
            await self._wire.close(INTERNAL_ERROR, reason)
            return False
        await self._wire.close(POLICY_VIOLATION, f"unexpected {frame.type} frame")
        return False

    async def _start(self, request: Request) -> bool:
        if request.id <= self._last:
            error = ErrorCode.INVALID_PARAMS
            message = "query IDs must increase"
        else:
            self._last = request.id
            if len(self._running) < _MAX_SOCKET_QUERIES:
                task = spawn_supervised(self._reply(request), "MCP query")
                self._running.add(task)
                task.add_done_callback(self._running.discard)
                return True
            error = ErrorCode.INTERNAL
            message = "too many pending queries"
        return await self._wire.send(self._answerer.failure(request.id, error, message))

    async def _reply(self, request: Request) -> None:
        reply = await self._answerer.prepare(request, query_only=True)
        await self._wire.send(reply)

    async def detach(self) -> None:
        for task in self._running:
            task.cancel()
        await asyncio.gather(*self._running, return_exceptions=True)
        self._answerer.detach()


@final
class ConnectionHandler:
    """Serves connections for the daemon's shared state.

    A connection earns no state until it passes the handshake.  A frame out of
    order, a wrong MAC, a second hello or a silent client closes the connection,
    logs why and changes nothing.  Afterwards the connection is bound to the one
    session its hello named; no request can name another.
    """

    __slots__ = ("_core", "_handshake")

    _handshake: ServerHandshake
    _core: DaemonCore

    def __new__(cls, token: str, core: DaemonCore) -> Self:
        """Create a handler that admits clients holding *token*."""
        self = super().__new__(cls)
        self._handshake = ServerHandshake(token, core)
        self._core = core
        return self

    async def handle(
        self,
        ws: Socket,
        peer: object,
        bindings: MutableMapping[str, tuple[Attachment, RequestAnswerer]],
        *,
        root: bool = False,
    ) -> None:
        """Serve *ws* until it closes."""
        wire = Wire(ws)
        key = token_urlsafe(32)
        try:
            attachment, hello = await self._handshake.authenticate(wire, binding=key)
        except HandshakeRefusedError as exc:
            logger.warning("refused a connection from %s: %s", peer, exc.reason)
            await wire.close(POLICY_VIOLATION, exc.reason)
            return
        attachment.on_replaced(partial(self._end_replaced, wire))
        attachment.on_ended(partial(self._end_ended, wire))
        answerer = RequestAnswerer(attachment, self._core)
        bindings[key] = attachment, answerer
        # HTTP and socket request IDs have separate acknowledgement queues.
        queries = self._queries(wire, attachment, hello, root=root)
        try:
            await self._serve(wire, attachment, queries)
        except ConnectionClosed:
            logger.debug("connection closed by the client", exc_info=True)
        finally:
            bindings.pop(key, None)
            answerer.detach()
            try:
                if queries is not None:
                    await queries.detach()
            finally:
                self._core.sessions.release(attachment)

    def _queries(
        self, wire: Wire, attachment: Attachment, hello: Hello, *, root: bool
    ) -> _RootQueries | None:
        if root and hello.client == "mcp" and not hello.ends:
            return _RootQueries(wire, RequestAnswerer(attachment, self._core))
        return None

    async def _serve(
        self, wire: Wire, attachment: Attachment, queries: _RootQueries | None
    ) -> None:
        """Keep subscriptions live. Only the original root endpoint carries queries."""
        subscriber = ArrivalSubscriber(wire, attachment, self._core)
        async for raw in wire:
            try:
                frame = self._decode(raw)
            except (FrameError, UnicodeDecodeError):
                await wire.close(POLICY_VIOLATION, "malformed frame")
                return
            if isinstance(frame, Subscribe):
                await wire.send(subscriber.start(frame))
            elif not await self._dispatch(wire, queries, frame):
                return

    @staticmethod
    async def _dispatch(
        wire: Wire, queries: _RootQueries | None, frame: AnyFrame
    ) -> bool:
        if queries is not None:
            return await queries.dispatch(frame)
        await wire.close(POLICY_VIOLATION, f"unexpected {frame.type} frame")
        return False

    @staticmethod
    def _decode(raw: str | bytes) -> AnyFrame:
        frame = Frames.decode(raw if isinstance(raw, str) else raw.decode())
        if frame.version != PROTOCOL_VERSION:
            raise FrameError("protocol version changed after hello")
        return frame

    @staticmethod
    def _end_replaced(wire: Wire) -> None:
        """Close the connection of a run a newer run has replaced."""
        spawn_supervised(
            wire.close(POLICY_VIOLATION, REPLACED_REASON), "close replaced run"
        )

    @staticmethod
    def _end_ended(wire: Wire) -> None:
        """Close the connection of a session that was ended."""
        spawn_supervised(
            wire.close(POLICY_VIOLATION, _ENDED_REASON), "close ended session"
        )
