"""Exercise a read whose HTTP reply never reaches the client."""

from __future__ import annotations

from typing import TYPE_CHECKING

from starlette.responses import Response

if TYPE_CHECKING:
    import asyncio

    import pytest
    from starlette.types import Receive, Scope, Send


def drop_read_reply(
    patch: pytest.MonkeyPatch, attempted: asyncio.Event | None = None
) -> None:
    """Wait for the client to give up after the daemon has built the read reply."""
    send_response = Response.__call__

    async def drop(
        response: Response, scope: Scope, receive: Receive, send: Send
    ) -> None:
        if scope["path"] == "/commands/read":
            if attempted is not None:
                attempted.set()
            while (await receive())["type"] != "http.disconnect":
                continue
            return
        await send_response(response, scope, receive, send)

    patch.setattr(Response, "__call__", drop)
