"""The connection to biffd, as the MCP server's link uses it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.client.held_reply import HeldReply
    from biff.wire.frames import Event

__all__ = ["DaemonConnection"]


class DaemonConnection(Protocol):
    """One open connection to biffd, bound to the session its hello named.

    ``DaemonClient`` is the real one; the MCP server's link depends only on this.
    """

    async def request(
        self, method: str, *, idempotency_key: JsonValue = None, **params: JsonValue
    ) -> JsonValue:
        """Run *method*, confirm its result at once, and return it."""
        ...

    async def request_held(
        self, method: str, *, idempotency_key: JsonValue = None, **params: JsonValue
    ) -> HeldReply:
        """Run *method* and hold its reply for the caller to confirm."""
        ...

    async def subscribe(self) -> None:
        """Ask biffd to push the session's events on this connection."""
        ...

    async def next_event(self) -> Event:
        """Return the next pushed event, waiting for one."""
        ...

    async def close(self) -> None:
        """Close the connection."""
        ...
