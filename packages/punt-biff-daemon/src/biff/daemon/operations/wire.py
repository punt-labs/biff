"""One client's WebSocket: frames written to it, and its close."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final, Protocol, Self, final

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from biff.wire.frame_base import MAX_FRAME_BYTES
from biff.wire.frames import Frames

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from websockets.asyncio.server import Server, ServerConnection
    from websockets.http11 import Request, Response

    from biff.wire.frame_proof import Proof
    from biff.wire.frame_reply import Reply
    from biff.wire.frames import Event

__all__ = ["INTERNAL_ERROR", "POLICY_VIOLATION", "Wire"]

logger = logging.getLogger(__name__)

POLICY_VIOLATION: Final = 1008
INTERNAL_ERROR: Final = 1011
_MAX_CLOSE_REASON_BYTES: Final = 120


class Socket(Protocol):
    """The transport needed to exchange session frames."""

    def __aiter__(self) -> AsyncIterator[str | bytes]: ...
    async def recv(self) -> str | bytes: ...
    async def send(self, message: str) -> None: ...
    async def close(self, code: int, reason: str) -> None: ...


@final
class Wire:
    """The daemon's end of one client's connection."""

    __slots__ = ("_ws",)

    _ws: Socket

    def __new__(cls, ws: Socket) -> Self:
        """Wrap the connection *ws*."""
        self = super().__new__(cls)
        self._ws = ws
        return self

    @staticmethod
    async def listen(
        handle: Callable[[ServerConnection], Awaitable[None]],
        host: str,
        port: int,
        process_request: Callable[[ServerConnection, Request], Response | None],
    ) -> Server:
        """Bind a listener on *host*:*port* that serves connections with *handle*."""
        return await serve(
            handle,
            host,
            port,
            process_request=process_request,
            # A browser always sends Origin; no page may reach the daemon.
            origins=[None],
            max_size=MAX_FRAME_BYTES,
        )

    def __aiter__(self) -> AsyncIterator[str | bytes]:
        """Iterate the frames the client sends, until it closes."""
        return self._ws.__aiter__()

    async def receive(self) -> str | bytes:
        """Return the next frame the client sends."""
        return await self._ws.recv()

    async def send(self, frame: Reply | Event | Proof) -> bool:
        """Write *frame*; ``False`` means the client had already left."""
        try:
            await self._ws.send(Frames.encode(frame))
        except ConnectionClosed:
            logger.debug("client left before the frame was sent", exc_info=True)
            return False
        return True

    async def close(self, code: int, reason: str) -> None:
        """Close the connection; a reason is at most 123 bytes, so it is clipped."""
        clipped = reason.encode()[:_MAX_CLOSE_REASON_BYTES].decode(errors="ignore")
        await self._ws.close(code, clipped)
