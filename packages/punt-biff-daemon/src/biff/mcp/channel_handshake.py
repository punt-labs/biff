"""What the channel loop tells the sender and the model when a client connects."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from biff.mcp.channel import ChannelLink
from biff.mcp.channel_instructions import INSTRUCTIONS
from biff.mcp.channel_reading import EventSink

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mcp.shared.dispatcher import DispatchContext, OnNotify, OnRequest
    from mcp.shared.transport_context import TransportContext


# Where the default instructions start teaching passive polling; channel mode
# replaces everything from here on with its own paragraph (events arrive).
PASSIVE_MARKER = "HOW YOU RECEIVE"


class Instructed(Protocol):
    """A server whose instructions text can be extended."""

    @property
    def instructions(self) -> str | None:
        """The text the server tells a client at ``initialize``."""
        ...

    @instructions.setter
    def instructions(self, value: str | None) -> None: ...


class ClientGate(Protocol):
    """What the server tells the channel's sender about the client."""

    def serve(self, link: EventSink) -> None:
        """Turn channel mode on for the connection *link* carries."""

    def initializing(self) -> None:
        """Close the gate: the client sent ``initialize`` and is not yet ready."""

    async def close(self) -> None:
        """Stop sending: the connection has ended."""

    def initialized(self) -> None:
        """Open the gate: the client sent ``notifications/initialized``."""


class ChannelHandshake:
    """Steps the channel loop takes when a client connects."""

    @staticmethod
    def open(server: Instructed, link: ChannelLink, emitter: ClientGate | None) -> None:
        """Make *link* the one connection, and tell *emitter* and the model about it.

        The server's instructions gain the emitter's paragraph on channel
        events; the emitter learns which link to send on.
        """
        if emitter is not None:
            emitter.serve(link)
            base = (server.instructions or "").partition(PASSIVE_MARKER)[0].rstrip()
            if INSTRUCTIONS not in base:  # once, however often this runs
                server.instructions = f"{base}\n\n{INSTRUCTIONS}"

    @staticmethod
    def watch(
        emitter: ClientGate | None, on_request: OnRequest, on_notify: OnNotify
    ) -> tuple[OnRequest, OnNotify]:
        """Wrap the dispatcher's callbacks so *emitter* hears when the client is ready.

        ``initialize`` closes the sender's gate, including a second one; the
        client's ``notifications/initialized`` opens it, after the SDK has
        handled it.  With no emitter the callbacks are returned as they are.
        """
        if emitter is None:
            return on_request, on_notify

        async def request(
            dctx: DispatchContext[TransportContext],
            method: str,
            params: Mapping[str, object] | None,
        ) -> dict[str, object]:
            if method == "initialize":
                emitter.initializing()
            return await on_request(dctx, method, params)

        async def notify(
            dctx: DispatchContext[TransportContext],
            method: str,
            params: Mapping[str, object] | None,
        ) -> None:
            await on_notify(dctx, method, params)
            if method == "notifications/initialized":
                emitter.initialized()

        return request, notify

    @staticmethod
    async def close(link: ChannelLink, emitter: ClientGate | None) -> None:
        """End the connection's side of channel mode: detach *link*, stop *emitter*."""
        link.detach()
        if emitter is not None:
            await emitter.close()
