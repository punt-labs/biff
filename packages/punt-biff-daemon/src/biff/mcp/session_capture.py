"""Capture the client's handshake session, so a changed tool list can be announced."""

from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING

from fastmcp.server.middleware import Middleware

from biff.mcp.channel_server import ChannelServer
from biff.mcp.handshake_delivery import HandshakeDelivery

if TYPE_CHECKING:
    from fastmcp.server.middleware import CallNext, MiddlewareContext

    from mcp.types import InitializeRequest, InitializeResult

__all__ = ["SessionCaptureMiddleware", "StdioServer"]


class StdioServer[LifespanT](ChannelServer[LifespanT]):
    """Keep the legacy single-session transport isolated to protocol tests."""

    async def serve_channel_stdio(self) -> None:
        """Bind the fixture's notification session before initialization."""
        HandshakeDelivery.for_process().serve_single_connection(self.channel_link)
        await super().serve_channel_stdio()


class SessionCaptureMiddleware(Middleware):
    """Capture the handshake-era session before the first tool call.

    Corresponds to ``CaptureSession`` in the Z model (notification.tex).
    """

    async def on_initialize(
        self,
        context: MiddlewareContext[InitializeRequest],
        call_next: CallNext[InitializeRequest, InitializeResult | None],
    ) -> InitializeResult | None:
        """Run the handshake, then keep the session it opened."""
        result = await call_next(context)
        ctx = context.fastmcp_context
        session = None
        with suppress(RuntimeError):
            session = ctx.session if ctx is not None else None
        if session is None:
            logging.getLogger(__name__).warning(
                "Handshake session not captured; changes stay owed"
            )
        else:
            await HandshakeDelivery.for_process().capture_session(session)
        return result
