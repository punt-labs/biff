"""Strip, validate, and bind the harness-declared ``_caller`` on every tool call."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from fastmcp.server.middleware import CallNext, Middleware, MiddlewareContext
from fastmcp.tools import ToolResult

from biff.biffd_refused import BiffdRefusedError
from biff.server.caller_policy import CallerPolicy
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


@final
class CallerIdentityMiddleware(Middleware):
    """Remove ``_caller`` before schema validation, then run the call inside *bind*.

    fastmcp 3 runs ``on_call_tool`` before the tool's argument schema is
    checked, so the undeclared ``_caller`` is popped here and never reaches
    a tool. Missing identity is refused unless the process explicitly declares
    a default caller at launch. Malformed identity is always refused.
    """

    _policy: CallerPolicy
    _pin: Callable[[], AbstractContextManager[None]]

    def __new__(
        cls, policy: CallerPolicy, pin: Callable[[], AbstractContextManager[None]]
    ) -> Self:
        """Bind calls through *policy*, holding *pin* open for each whole call."""
        self = super().__new__(cls)
        self._policy = policy
        self._pin = pin
        return self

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


@final
class CheckoutMiddleware(Middleware):
    """Keep both MCP transports dormant without replacing their tools."""

    _state: ServerState

    def __new__(cls, state: ServerState) -> Self:
        """Gate tool calls on whether *state*'s checkout is switched off."""
        self = super().__new__(cls)
        self._state = state
        return self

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
