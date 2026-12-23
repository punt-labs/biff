"""Wire: frames written to a client's WebSocket, and its close."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast

import pytest
from starlette.websockets import WebSocket
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, ConnectionClosedOK

from biff.daemon.operations.wire import POLICY_VIOLATION, Wire
from biff.daemon.rest.listener import SessionSocket
from biff.wire.frame_reply import Reply
from biff.wire.frames import Frames

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from starlette.types import Message
    from websockets.asyncio.server import ServerConnection


class _FakeSocket:
    """The parts of a server connection a Wire uses, recording what it is given."""

    sent: list[str]
    closes: list[tuple[int, str]]
    _closed: bool
    _incoming: list[str]

    def __new__(cls, *, closed: bool = False, incoming: tuple[str, ...] = ()) -> Self:
        self = super().__new__(cls)
        self.sent = []
        self.closes = []
        self._closed = closed
        self._incoming = list(incoming)
        return self

    async def send(self, text: str) -> None:
        if self._closed:
            raise ConnectionClosedOK(None, None)
        self.sent.append(text)

    async def close(self, code: int, reason: str) -> None:
        self.closes.append((code, reason))

    async def recv(self) -> str:
        return self._incoming.pop(0)

    def __aiter__(self) -> AsyncIterator[str]:
        return self._frames()

    async def _frames(self) -> AsyncIterator[str]:
        for text in self._incoming:
            yield text


def _wire(socket: _FakeSocket) -> Wire:
    return Wire(cast("ServerConnection", socket))


async def test_client_leaving_before_challenge_does_not_get_a_second_close() -> None:
    events = iter(["websocket.connect", "websocket.disconnect"])
    sent: list[str] = []

    async def receive() -> Message:
        return {"type": next(events)}

    async def send(message: Message) -> None:
        sent.append(message["type"])

    ws = WebSocket({"type": "websocket"}, receive, send)
    await ws.accept()
    wire = Wire(SessionSocket(ws))
    with pytest.raises(ConnectionClosed):
        await wire.receive()
    await wire.close(POLICY_VIOLATION, "client left")
    assert sent == ["websocket.accept"]


async def test_send_writes_the_encoded_frame_and_says_so() -> None:
    socket = _FakeSocket()
    reply = Reply(id=3, result={"ok": True})
    assert await _wire(socket).send(reply) is True
    assert socket.sent == [Frames.encode(reply)]


async def test_send_to_a_client_that_left_returns_false() -> None:
    socket = _FakeSocket(closed=True)
    assert await _wire(socket).send(Reply(id=3, result=None)) is False
    assert socket.sent == []


async def test_close_clips_a_reason_longer_than_a_close_frame_allows() -> None:
    socket = _FakeSocket()
    await _wire(socket).close(POLICY_VIOLATION, "é" * 200)
    code, reason = socket.closes[0]
    assert code == POLICY_VIOLATION
    assert len(reason.encode()) <= 120
    assert reason == "é" * 60


async def test_receive_returns_the_next_frame_the_client_sent() -> None:
    assert await _wire(_FakeSocket(incoming=("a", "b"))).receive() == "a"


async def test_iterating_yields_every_frame_the_client_sends() -> None:
    wire = _wire(_FakeSocket(incoming=("a", "b")))
    assert [raw async for raw in wire] == ["a", "b"]


async def test_listen_serves_a_connection_with_the_handler() -> None:
    seen: list[str] = []

    async def handle(ws: ServerConnection) -> None:
        seen.append(str(await ws.recv()))

    server = await Wire.listen(handle, "127.0.0.1", 0, lambda _ws, _request: None)
    port = server.sockets[0].getsockname()[1]
    async with connect(f"ws://127.0.0.1:{port}", proxy=None) as client:
        await client.send("hello")
        await client.wait_closed()
    server.close()
    await server.wait_closed()
    assert seen == ["hello"]
