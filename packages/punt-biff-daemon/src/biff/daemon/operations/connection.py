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
from biff.daemon.operations.wire import POLICY_VIOLATION, Wire
from biff.wire.frame_client import Subscribe
from biff.wire.frames import FrameError, Frames

if TYPE_CHECKING:
    from collections.abc import MutableMapping

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.wire import Socket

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
    ) -> None:
        """Serve *ws* until it closes."""
        wire = Wire(ws)
        key = token_urlsafe(32)
        try:
            attachment = await self._handshake.authenticate(wire, binding=key)
        except HandshakeRefusedError as exc:
            logger.warning("refused a connection from %s: %s", peer, exc.reason)
            await wire.close(POLICY_VIOLATION, exc.reason)
            return
        attachment.on_replaced(partial(self._end_replaced, wire))
        attachment.on_ended(partial(self._end_ended, wire))
        answerer = RequestAnswerer(attachment, self._core)
        bindings[key] = attachment, answerer
        try:
            await self._serve(wire, attachment)
        except ConnectionClosed:
            logger.debug("connection closed by the client", exc_info=True)
        finally:
            bindings.pop(key, None)
            answerer.detach()
            self._core.sessions.release(attachment)

    async def _serve(self, wire: Wire, attachment: Attachment) -> None:
        """Keep the binding live and accept subscriptions only."""
        subscriber = ArrivalSubscriber(wire, attachment, self._core)
        async for raw in wire:
            try:
                frame = Frames.decode(raw if isinstance(raw, str) else raw.decode())
            except (FrameError, UnicodeDecodeError):
                await wire.close(POLICY_VIOLATION, "malformed frame")
                return
            if not isinstance(frame, Subscribe):
                await wire.close(POLICY_VIOLATION, f"unexpected {frame.type} frame")
                return
            await wire.send(subscriber.start(frame))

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
