"""A test client that declares a ``_caller`` the way the stamping hook does."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any, Self

from fastmcp import Client

from biff.client.caller_identity import CALLER_KEY
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    import mcp.types
    from fastmcp.client.client import ConnectMode
    from fastmcp.client.messages import MessageHandler
    from fastmcp.client.progress import ProgressHandler
    from fastmcp.client.transports import ClientTransport

    from biff.server.state import ServerState

# A main-thread caller: the stamping hook sends the main-thread agent id,
# which a test cannot corroborate, so the fixture states one directly.
DEFAULT_CALLER: dict[str, str] = {"session_id": "test-session", "agent_id": "4242"}


class StampedClient(Client[Any]):
    """A :class:`fastmcp.Client` whose tool calls carry ``_caller``.

    The caller is :data:`DEFAULT_CALLER`.  :meth:`declaring` builds one that acts
    as a different session or a subagent, or sends no ``_caller`` at all (the
    unidentified-call path).  A ``_caller`` already
    present in a call's arguments is never replaced.
    """

    # None is a client that sends no ``_caller``, the unidentified-call path.
    _caller: dict[str, str] | None = DEFAULT_CALLER

    @classmethod
    def declaring(
        cls,
        caller: dict[str, str] | None,
        transport: ClientTransport,
        *,
        message_handler: MessageHandler | None = None,
        mode: ConnectMode = "auto",
    ) -> Self:
        """Build a client over *transport* whose calls carry *caller*.

        ``None`` sends no ``_caller``.  *message_handler* and *mode* are the
        two options of fastmcp's ``Client`` the tests use.
        """
        client = cls(transport, message_handler=message_handler, mode=mode)
        client._caller = caller
        return client

    async def call_tool_mcp(
        self,
        name: str,
        arguments: dict[str, Any],
        progress_handler: ProgressHandler | None = None,
        timeout: datetime.timedelta | float | int | None = None,
        meta: dict[str, Any] | None = None,
    ) -> mcp.types.CallToolResult:
        """Send the call with ``_caller`` added unless the test supplied one."""
        if self._caller is not None and CALLER_KEY not in arguments:
            arguments = {**arguments, CALLER_KEY: self._caller}
        return await super().call_tool_mcp(
            name, arguments, progress_handler, timeout, meta
        )


def caller_for(session_id: str) -> dict[str, str]:
    """Build a main-thread ``_caller`` declaring *session_id*."""
    return {"session_id": session_id, "agent_id": "4242"}


def bound_to(state: ServerState, session_id: str = "test-session") -> ServerState:
    """Bind *state* to *session_id* ahead of its first call and return it.

    Binding names the session without registering it, so a test can read
    the state's tty and session key before the first identified call attaches.
    """
    state.bind(SessionRouting(session_id), off=state.checkout.off)
    return state
