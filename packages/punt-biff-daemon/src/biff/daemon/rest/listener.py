"""One loopback listener for HTTP, the session lifetime and event streams."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING, Self, final, override

from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.routing import Route, Router, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect, WebSocketState
from uvicorn import Config
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.server import ServerState
from websockets.exceptions import ConnectionClosed

from biff.daemon.events.router import EventRouter
from biff.daemon.operations.connection import ConnectionHandler
from biff.daemon.rest.api import Rest
from biff.daemon.rest.jobs import Jobs
from biff.daemon.rest.proxy_auth import ProxyAuth
from biff.wire.frame_base import MAX_FRAME_BYTES

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import BaseRoute
    from starlette.types import ASGIApp, Receive, Scope, Send

    from biff.daemon.operations.core import DaemonCore

type Extensions = Callable[[DaemonCore, str, ProxyAuth, Jobs], list[BaseRoute]]


def _local_only(app: ASGIApp) -> ASGIApp:
    async def guard(scope: Scope, receive: Receive, send: Send) -> None:
        if "origin" in Headers(scope=scope):
            if scope["type"] == "websocket":
                await WebSocket(scope, receive, send).close()
            else:
                await Response(status_code=403)(scope, receive, send)
            return
        await app(scope, receive, send)

    return guard


@final
class LocalHTTP(H11Protocol):
    """Distinguish a quiet port probe from an incomplete HTTP handshake."""

    _partial = False
    _opening = True

    @override
    def data_received(self, data: bytes) -> None:
        """Require CRLF on the opening request, including across packet cuts."""
        if not self._check_header(data):
            return
        super().data_received(data)
        if self.transport.is_closing():
            self._partial = False

    def _check_header(self, data: bytes) -> bool:
        if not self._opening:
            return True
        first = self.conn.trailing_data[0] + data
        head, end, _ = first.partition(b"\r\n\r\n")
        if b"\n" in head.replace(b"\r\n", b""):
            self._partial = False
            self.logger.warning("Invalid HTTP request received: expected CRLF")
            self.send_400_response("Invalid HTTP request received.")
            return False
        self._opening = not end
        self._partial = self._opening
        return True

    @override
    def connection_lost(self, exc: Exception | None) -> None:
        """Report a truncated header once, without any of its contents."""
        if self._partial:
            self.logger.warning("Invalid HTTP request received: incomplete headers")
        super().connection_lost(exc)


@final
class SessionSocket:
    """Translate the web server's disconnects into the wire's close signal."""

    __slots__ = ("_ws",)
    _ws: WebSocket

    def __new__(cls, ws: WebSocket) -> Self:
        """Wrap a WebSocket accepted by the local listener."""
        self = super().__new__(cls)
        self._ws = ws
        return self

    async def __aiter__(self) -> AsyncIterator[str | bytes]:
        while True:
            yield await self.recv()

    async def recv(self) -> str | bytes:
        """Read a text or binary session frame."""
        message = await self._ws.receive()
        if message["type"] == "websocket.disconnect":
            raise ConnectionClosed(None, None)
        text = message.get("text")
        return text if isinstance(text, str) else bytes(message["bytes"])

    async def send(self, message: str) -> None:
        """Forward a reply to the attached peer."""
        if self._ws.application_state != WebSocketState.CONNECTED:
            raise ConnectionClosed(None, None)
        try:
            await self._ws.send_text(message)
        except WebSocketDisconnect as exc:
            raise ConnectionClosed(None, None) from exc

    async def close(self, code: int, reason: str) -> None:
        """Close a connected socket once."""
        if (
            self._ws.client_state
            == self._ws.application_state
            == WebSocketState.CONNECTED
        ):
            await self._ws.close(code, reason)


@final
class Listener:
    """Biff owns signals and shutdown. Embed the HTTP protocol on its event loop."""

    __slots__ = ("_auth", "_events", "_extra", "_handler", "_rest", "_server", "_state")
    _extra: list[BaseRoute]
    _auth: ProxyAuth
    _events: Callable[[WebSocket], Awaitable[None]]
    _state: ServerState
    _handler: ConnectionHandler
    _rest: Rest
    _server: asyncio.Server

    def __new__(
        cls, core: DaemonCore, token: str, extensions: Extensions | None
    ) -> Self:
        """Use one session table and command registry across transports."""
        self = super().__new__(cls)
        self._state = ServerState()
        self._auth = ProxyAuth(token)
        self._handler = ConnectionHandler(token, core)
        events = EventRouter(redeem=self._auth.redeem)
        self._events = partial(self._stream, events, core, token)
        jobs = Jobs()
        self._extra = extensions(core, token, self._auth, jobs) if extensions else []
        self._rest = Rest(core.methods.names, jobs)
        return self

    async def start(
        self, port: int, health: Callable[[Request], Awaitable[JSONResponse]]
    ) -> int:
        """Bind before publishing the port. Never trust forwarded headers."""
        router = Router(
            routes=[
                Route("/health", health),
                WebSocketRoute("/", self._session),
                WebSocketRoute("/session", self._session),
                WebSocketRoute("/events", self._events),
                *self._auth.routes(),
                *self._rest.routes(),
                *self._extra,
            ],
            redirect_slashes=False,
        )
        config = Config(
            _local_only(router),
            http="h11",
            ws="websockets-sansio",
            ws_max_size=MAX_FRAME_BYTES,
            proxy_headers=False,
            access_log=False,
            log_config=None,
            lifespan="off",
        )
        config.load()
        factory = partial(
            LocalHTTP, config=config, server_state=self._state, app_state={}
        )
        self._server = await asyncio.get_running_loop().create_server(
            factory, "127.0.0.1", port
        )
        return int(self._server.sockets[0].getsockname()[1])

    async def _stream(
        self, router: EventRouter, core: DaemonCore, token: str, ws: WebSocket
    ) -> None:
        binding = self._rest.binding(ws.headers, "Session ")
        await router.serve(ws, core, token, bound=binding[0] if binding else None)

    async def _session(self, ws: WebSocket) -> None:
        await ws.accept()
        await self._handler.handle(
            SessionSocket(ws),
            ws.client,
            self._rest.bindings,
            root=ws.scope["path"] == "/",
        )

    def close(self) -> None:
        """Stop accepting clients and wake all open connections."""
        self._server.close()
        self._rest.stop()
        for connection in tuple(self._state.connections):
            connection.shutdown()

    async def wait_closed(self) -> None:
        """Drain accepted requests before the relay hand-back."""
        try:
            await self._server.wait_closed()
            await asyncio.gather(*self._state.tasks, return_exceptions=True)
        finally:
            remaining = tuple(self._state.tasks)
            for task in remaining:
                task.cancel()
            await asyncio.gather(*remaining, return_exceptions=True)
            await self._rest.close()
