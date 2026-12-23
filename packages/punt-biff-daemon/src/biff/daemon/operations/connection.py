"""One WebSocket connection: authenticate, bind to a session, serve its frames."""

from __future__ import annotations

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
from biff.wire.frames import FrameError, Frames

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Socket
    from biff.wire.frame_client import Hello
    from biff.wire.frames import AnyFrame

__all__ = ["ConnectionHandler"]

logger = logging.getLogger(__name__)

_ENDED_REASON = "session ended"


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
        queries = self._queries(attachment, hello, root=root)
        try:
            await self._serve(wire, attachment, queries)
        except ConnectionClosed:
            logger.debug("connection closed by the client", exc_info=True)
        finally:
            bindings.pop(key, None)
            if queries is not None:
                queries.detach()
            answerer.detach()
            self._core.sessions.release(attachment)

    def _queries(
        self, attachment: Attachment, hello: Hello, *, root: bool
    ) -> RequestAnswerer | None:
        if root and hello.client == "mcp" and not hello.ends:
            return RequestAnswerer(attachment, self._core)
        return None

    async def _serve(
        self, wire: Wire, attachment: Attachment, queries: RequestAnswerer | None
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
            elif not await self._query(wire, queries, frame):
                return

    @staticmethod
    def _decode(raw: str | bytes) -> AnyFrame:
        frame = Frames.decode(raw if isinstance(raw, str) else raw.decode())
        if frame.version != PROTOCOL_VERSION:
            raise FrameError("protocol version changed after hello")
        return frame

    @staticmethod
    async def _query(
        wire: Wire, queries: RequestAnswerer | None, frame: AnyFrame
    ) -> bool:
        if queries is not None:
            if frame.type == "request":
                return await wire.send(await queries.prepare(frame, query_only=True))
            if frame.type == "ack":
                if await queries.confirm(frame):
                    return True
                reason = "acknowledgement failed; reconnect and read again"
                await wire.close(INTERNAL_ERROR, reason)
                return False
        await wire.close(POLICY_VIOLATION, f"unexpected {frame.type} frame")
        return False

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
