"""A NATS server that sends INFO with a nonce and then goes quiet."""

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

_INFO = {
    "server_id": "fake",
    "version": "2.10.0",
    "host": "127.0.0.1",
    "port": 0,
    "max_payload": 1048576,
    "proto": 1,
    "auth_required": True,
    "nonce": "abcdef",
    "headers": True,
}


async def _greet(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Send INFO, which makes the client sign the nonce, then hold the line."""
    writer.write(b"INFO " + json.dumps(_INFO).encode() + b"\r\n")
    await writer.drain()
    await asyncio.sleep(5)
    writer.close()


@asynccontextmanager
async def serving() -> AsyncGenerator[int]:
    """Yield the port of a server running in the current event loop."""
    server = await asyncio.start_server(_greet, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()


@contextmanager
def serving_in_thread() -> Generator[int]:
    """Yield the port of a server running in its own thread and event loop.

    For callers that run their own event loop to completion, as ``biff doctor``
    does with ``asyncio.run``.
    """
    loop = asyncio.new_event_loop()
    ready = threading.Event()
    stop = asyncio.Event()
    ports: list[int] = []

    async def _run() -> None:
        async with serving() as port:
            ports.append(port)
            ready.set()
            await stop.wait()

    thread = threading.Thread(target=loop.run_until_complete, args=(_run(),))
    thread.start()
    ready.wait()
    try:
        yield ports[0]
    finally:
        loop.call_soon_threadsafe(stop.set)
        thread.join()
        loop.close()
