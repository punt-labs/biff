"""Authenticated WebSocket and Streamable HTTP transports on /mcp."""

from __future__ import annotations

import asyncio
import hmac
from dataclasses import dataclass
from typing import TYPE_CHECKING

import anyio
from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter
from pydantic import ValidationError
from starlette.datastructures import Headers
from starlette.responses import PlainTextResponse
from starlette.routing import BaseRoute, Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.mcp.host import Host
from biff.daemon.mcp.http_lease import HttpLeases
from biff.daemon.mcp.proxy_identity import validate_headers
from biff.wire.frame_client import Hello

if TYPE_CHECKING:
    from collections.abc import Callable

    from anyio.streams.memory import MemoryObjectSendStream
    from starlette.types import Message, Receive, Scope, Send

    from biff.daemon.operations.core import DaemonCore

__all__ = ["routes"]


@dataclass(frozen=True, slots=True)
class _Socket:
    """One JSON-RPC message per proxy frame."""

    ws: WebSocket

    async def send(self, item: SessionMessage, /) -> None:
        try:
            await self.ws.send_text(
                item.message.model_dump_json(by_alias=True, exclude_unset=True)
            )
        except WebSocketDisconnect as exc:
            raise anyio.BrokenResourceError from exc

    async def aclose(self) -> None:
        """Leave socket closure to the route."""

    async def read(
        self, stream: MemoryObjectSendStream[SessionMessage | Exception]
    ) -> None:
        async with stream:
            while True:
                frame = await self.ws.receive()
                if frame["type"] == "websocket.disconnect":
                    return
                text = frame.get("text")
                if not isinstance(text, str):
                    await self.ws.close(code=1003)
                    return
                try:
                    message = jsonrpc_message_adapter.validate_json(text, by_name=False)
                except ValidationError as exc:
                    await stream.send(exc)
                else:
                    await stream.send(SessionMessage(message))

    async def serve(self, host: Host) -> None:
        async with host.serve(channel=True) as server:
            offered = self.ws.scope.get("subprotocols", [])
            await self.ws.accept(subprotocol="mcp" if "mcp" in offered else None)
            sender, reader = anyio.create_memory_object_stream[
                SessionMessage | Exception
            ]()
            async with anyio.create_task_group() as group:

                async def replaced() -> None:
                    await host.ended.wait()
                    await self.ws.close(code=1008)
                    group.cancel_scope.cancel()

                group.start_soon(replaced)
                group.start_soon(self.read, sender)
                link = server.channel_link
                await server.serve_channel(
                    link.observe_reads(reader), link.observe(self)
                )
                group.cancel_scope.cancel()


@dataclass(frozen=True, slots=True)
class _Response:
    """Observe the wire before accepting a read as eligible for confirmation."""

    host: Host
    receive: Receive
    send: Send

    async def serve(self, scope: Scope) -> None:
        successful = False

        async def write(message: Message) -> None:
            nonlocal successful
            if message["type"] == "http.response.start":
                successful = message["status"] == 200
            if (
                not successful
                or message["type"] != "http.response.body"
                or message.get("more_body", False)
            ):
                await self.send(message)
                return
            if self.host.receipt.pending is not None:
                if not await self._send_read(message):
                    return
            else:
                await self.send(message)
            self.host.receipt.completed()

        async with self.host.http() as manager:
            await manager.handle_request(scope, self.receive, write)

    async def _send_read(self, message: Message) -> bool:
        # Uvicorn silently drops writes to a departed peer. Keep the response
        # open while checking receive: after the final frame Uvicorn reports
        # http.disconnect even on a successful exchange. A clean send alone
        # still never settles mail; the run must make another tool call.
        await self.send({**message, "more_body": True})
        with anyio.move_on_after(0.01):
            if (await self.receive())["type"] == "http.disconnect":
                return False
        await self.send({"type": "http.response.body", "body": b""})
        return True


@dataclass(frozen=True, slots=True, repr=False)
class _Endpoint:
    core: DaemonCore
    token: str
    redeem: Callable[[list[str]], bool] | None
    leases: HttpLeases

    def authenticated(self, headers: Headers) -> bool:
        values = headers.getlist("authorization")
        if self.redeem is not None:
            return self.redeem(values)
        return (
            bool(self.token)
            and len(values) == 1
            and hmac.compare_digest(values[0].encode(), f"Bearer {self.token}".encode())
        )

    async def host(self, headers: Headers) -> Host:
        """Authenticate separately; no legacy wire challenge crosses this boundary."""
        validate_headers(headers, mcp=True)
        cwd = headers.get("x-biff-cwd", "")
        if not cwd:
            msg = "expected an absolute X-Biff-Cwd"
            raise ValueError(msg)
        session = headers.get("x-biff-session", "")
        run = headers.get("x-biff-run", "")
        registration = ""
        user = ""
        proof = ""
        if session.startswith("biff.v1."):
            reference, _, proof = session.removeprefix("biff.v1.").partition(".")
            registration = "biff.v1." + reference
            session, run, user = self._registered(registration, cwd)
        hello = Hello(
            client="mcp",
            mac="0" * 64,
            cwd=cwd,
            session_id=session,
            main_agent_id=run,
            user=user,
            account_proof=proof or None,
        )
        async with asyncio.timeout(self.core.attach_timeout):
            resolved = await self.core.resolver.resolve(hello)
        return Host(
            self.core,
            hello,
            resolved,
            asyncio.Event(),
            self.leases,
            registration=registration,
        )

    def _registered(self, reference: str, cwd: str) -> tuple[str, str, str]:
        for held in self.core.sessions.snapshot().values():
            if held.life.is_ended:
                continue
            if held.cwd == cwd and held.life.proxy.matches(reference, held.run):
                return held.session_id, held.run, held.context.user
        raise ValueError("no current MCP registration")

    async def websocket(self, ws: WebSocket) -> None:
        if not self.authenticated(ws.headers):
            await ws.close(code=1008)
            return
        try:
            host = await self.host(ws.headers)
            await _Socket(ws).serve(host)
        except (ValueError, RefusalError, *RELAY_ERRORS):
            await ws.close(code=1008)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        headers = Headers(scope=scope)
        if not self.authenticated(headers):
            await PlainTextResponse(
                "Unauthorized", status_code=401, headers={"WWW-Authenticate": "Bearer"}
            )(scope, receive, send)
            return
        try:
            host = await self.host(headers)
            await _Response(host, receive, send).serve(scope)
        except ValueError:
            await PlainTextResponse("Invalid MCP identity", status_code=400)(
                scope, receive, send
            )
        except RefusalError:
            await PlainTextResponse("Session refused", status_code=409)(
                scope, receive, send
            )
        except RELAY_ERRORS:
            await PlainTextResponse("Relay unavailable", status_code=503)(
                scope, receive, send
            )


def routes(
    core: DaemonCore, token: str, redeem: Callable[[list[str]], bool] | None = None
) -> list[BaseRoute]:
    """Serve both MCP transports on the daemon's existing Starlette listener."""
    endpoint = _Endpoint(core, token, redeem, HttpLeases(core))
    return [
        WebSocketRoute("/mcp", endpoint.websocket),
        Route("/mcp", endpoint, methods=["GET", "POST", "DELETE"]),
    ]
