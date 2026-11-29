"""Capture the client's handshake session, so a changed tool list can be announced."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastmcp.server.middleware import Middleware

from biff.server.channel_server import ChannelServer

if TYPE_CHECKING:
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from mcp.types import InitializeRequest, InitializeResult

__all__ = ["SessionCaptureMiddleware"]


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
        await ChannelServer.capture_handshake_session(context.fastmcp_context)
        return result
