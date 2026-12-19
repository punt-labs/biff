"""Run the installed biffd, recording only MCP routing and lifecycle evidence."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import patch

from starlette.websockets import WebSocket

if TYPE_CHECKING:
    from starlette.types import Message

_receive = WebSocket.receive


async def observe(socket: WebSocket) -> Message:
    """A tools/list after initialization proves traffic on the accepted socket."""
    frame = await _receive(socket)
    if socket.scope["path"] == "/mcp":
        event = frame["type"]
        if event == "websocket.receive" and frame.get("text"):
            event = json.loads(frame["text"]).get("method")
        if event in ("websocket.connect", "tools/list", "websocket.disconnect"):
            headers = [
                socket.headers.get(f"x-biff-{k}") for k in ("session", "run", "cwd")
            ]
            with Path("connections.jsonl").open("a") as stream:
                print(json.dumps([event, *headers]), file=stream)
    return frame


if __name__ == "__main__":
    sys.argv.pop(0)
    with patch.object(WebSocket, "receive", observe):
        runpy.run_path(sys.argv[0], run_name="__main__")
