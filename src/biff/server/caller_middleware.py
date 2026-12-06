"""Strip, validate, and bind the harness-declared ``_caller`` on every tool call."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult

from biff.server.caller_policy import CallerPolicy
from biff.server.daemon_calls import BiffdRefusedError
from biff.server.dormant_guard import DISABLED_NOTICE

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from mcp.types import CallToolRequestParams

    from biff.server.state import ServerState


_LOCAL_TOOLS = {"biff", "biff_relay"}
"""The tools that read or write settings files and need no biffd."""

_DORMANT_TOOLS = {
    "biff",
    "status",
    "biff_relay",
    "get_poll_status",
    "set_poll_interval",
}


class CallerIdentityMiddleware(Middleware):
    """Remove ``_caller`` before schema validation, then run the call inside *bind*.

    fastmcp 3 runs ``on_call_tool`` before the tool's argument schema is
    checked, so the undeclared ``_caller`` is popped here and never reaches
    a tool. Missing identity is refused unless the process explicitly declares
    a default caller at launch. Malformed identity is always refused.
    """

    def __init__(
        self, policy: CallerPolicy, pin: Callable[[], AbstractContextManager[None]]
    ) -> None:
        self._policy = policy
        self._pin = pin

    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Validate caller identity and dispatch the tool within its session.

        Raises:
            ToolError: The caller identity is missing or malformed, or the tool fails.
        """
        caller = self._policy.resolve(context.message.arguments)
        entered = False
        # One reading of the markers for the whole call, taken by its first
        # reader once the bind has waited its turn; a settings tool run after a
        # refused bind answers with the same one.
        with self._pin():
            try:
                async with self._policy.bind(caller):
                    entered = True
                    return await call_next(context)
            except BiffdRefusedError:
                # The settings tools need the caller's identity only: a person
                # whose biffd refuses this process must still be able to disable
                # biff or change the relay.  A refusal after the tool began is
                # the tool's own.
                if entered or context.message.name not in _LOCAL_TOOLS:
                    raise
            return await call_next(context)


class CheckoutMiddleware(Middleware):
    """Keep both MCP transports dormant without replacing their tools."""

    def __init__(self, state: ServerState) -> None:
        self._state = state

    async def on_call_tool(
        self,
        context: MiddlewareContext[CallToolRequestParams],
        call_next: CallNext[CallToolRequestParams, ToolResult],
    ) -> ToolResult:
        """Let users configure or activate Biff without enabling messaging."""
        if self._state.checkout.off and context.message.name not in _DORMANT_TOOLS:
            return ToolResult(
                content=DISABLED_NOTICE, structured_content={"result": DISABLED_NOTICE}
            )
        return await call_next(context)
