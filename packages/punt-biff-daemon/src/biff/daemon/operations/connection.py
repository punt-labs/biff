"""One WebSocket connection: authenticate, bind to a session, serve its frames."""

from __future__ import annotations

import asyncio
import logging
from functools import partial
from typing import TYPE_CHECKING, Self, final

from websockets.exceptions import ConnectionClosed

from biff.daemon.domain.refusal import HandshakeRefusedError
from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.handshake import ServerHandshake
from biff.daemon.operations.request_answerer import REPLACED_REASON, RequestAnswerer
from biff.daemon.operations.subscribing import ArrivalSubscriber
from biff.daemon.operations.wire import POLICY_VIOLATION, Wire
from biff.wire.frame_ack import Ack
from biff.wire.frame_client import Request, Subscribe
from biff.wire.frames import FrameError, Frames

if TYPE_CHECKING:
    from collections.abc import Callable

    from websockets.asyncio.server import Server, ServerConnection
    from websockets.http11 import Request as HttpRequest, Response

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore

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

    @staticmethod
    async def listen(
        handler: ConnectionHandler,
        host: str,
        port: int,
        process_request: Callable[[ServerConnection, HttpRequest], Response | None],
    ) -> Server:
        """Bind a listener on *host*:*port* that serves connections with *handler*."""
        return await Wire.listen(handler.handle, host, port, process_request)

    async def handle(self, ws: ServerConnection) -> None:
        """Serve *ws* until it closes."""
        peer = ws.remote_address
        wire = Wire(ws)
        try:
            attachment = await self._handshake.authenticate(wire)
        except HandshakeRefusedError as exc:
            logger.warning("refused a connection from %s: %s", peer, exc.reason)
            await wire.close(POLICY_VIOLATION, exc.reason)
            return
        attachment.on_replaced(partial(self._end_replaced, wire))
        attachment.on_ended(partial(self._end_ended, wire))
        try:
            await self._serve(wire, attachment)
        except ConnectionClosed:
            logger.debug("connection closed by the client", exc_info=True)
        finally:
            self._core.sessions.release(attachment)

    async def _serve(self, wire: Wire, attachment: Attachment) -> None:
        """Answer frames until the connection ends; requests run concurrently."""
        running: set[asyncio.Task[None]] = set()
        answerer = RequestAnswerer(wire, attachment, self._core)
        subscriber = ArrivalSubscriber(wire, attachment, self._core)
        try:
            async for raw in wire:
                try:
                    text = raw if isinstance(raw, str) else raw.decode()
                    frame = Frames.decode(text)
                except (FrameError, UnicodeDecodeError):
                    await wire.close(POLICY_VIOLATION, "malformed frame")
                    return
                if isinstance(frame, Request):
                    task = spawn_supervised(
                        answerer.reply(frame), f"request {frame.method}"
                    )
                    running.add(task)
                    task.add_done_callback(running.discard)
                elif isinstance(frame, Ack):
                    # In order with the requests: a read sent after the ack must
                    # not fetch mail the ack is about to mark read.
                    await answerer.confirm(frame)
                elif isinstance(frame, Subscribe):
                    await wire.send(subscriber.start(frame))
                else:
                    reason = f"unexpected {frame.type} frame"
                    await wire.close(POLICY_VIOLATION, reason)
                    return
        finally:
            for task in running:
                task.cancel()
            if answerer.unconfirmed:
                logger.info(
                    "connection ended with %d replies unconfirmed; their mail "
                    "stays unread",
                    answerer.unconfirmed,
                )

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
