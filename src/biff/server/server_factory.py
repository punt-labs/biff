"""Build the FastMCP server a session talks to, with its local tools registered."""

from __future__ import annotations

import asyncio
import os
import signal
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Final, Self, final

from biff.server.app import LiveSession
from biff.server.caller_middleware import CheckoutMiddleware
from biff.server.caller_policy import CallerPolicy
from biff.server.channel_server import ChannelServer
from biff.server.relay_lifecycle import RelayLifecycle
from biff.server.server_instructions import SERVER_INSTRUCTIONS
from biff.server.session_capture import SessionCaptureMiddleware
from biff.server.state import ServerState
from biff.server.tools import register_all_tools

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from contextlib import AbstractAsyncContextManager

    from fastmcp import FastMCP

    from biff.client.caller_identity import CallerIdentity

__all__ = ["ServerFactory"]

_SIGNALS: Final = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)


@final
class ServerFactory:
    """Creates the FastMCP server for one process configuration."""

    __slots__ = ("_default_caller", "_state")

    _state: ServerState
    _default_caller: CallerIdentity | None  # None: no launch identity was named

    def __new__(
        cls, state: ServerState, default_caller: CallerIdentity | None = None
    ) -> Self:
        """Build for *state*; *default_caller* is the launch identity, if any."""
        self = super().__new__(cls)
        self._state = state
        self._default_caller = default_caller
        return self

    @classmethod
    def create_server(
        cls, state: ServerState, *, default_caller: CallerIdentity | None = None
    ) -> ChannelServer[ServerState]:
        """Create the FastMCP server for *state*, with its local tools registered.

        The messaging tools are biffd's: ``McpAssembly.answer_from`` adds them.

        Args:
            state: The process configuration and session resources.
            default_caller: Explicit launch identity for unstamped calls and startup.
        """
        return cls(state, default_caller).server()

    def server(self) -> ChannelServer[ServerState]:
        """Return the server, its middleware and its local tools in place."""
        state = self._state
        live = LiveSession()

        def accept_caller(
            caller: CallerIdentity,
        ) -> AbstractAsyncContextManager[None]:
            return live.call(state, caller)

        startup_policy = CallerPolicy(accept_caller, self._default_caller)
        mcp = ChannelServer[ServerState](
            "biff",
            instructions=SERVER_INSTRUCTIONS,
            lifespan=self._lifespan(live, startup_policy.startup),
        )
        policy = CallerPolicy(
            lambda caller: RelayLifecycle.tool_call(accept_caller(caller)),
            self._default_caller,
        )
        mcp.configure_transport(
            state.tool_events,
            SessionCaptureMiddleware(),
            policy,
            state.checkout.reserved,
        )
        if state.checkout.follow_enablement:
            mcp.add_middleware(CheckoutMiddleware(state))
        mcp.attach_emitter(state.emitter)
        register_all_tools(mcp, state)
        return mcp

    def _lifespan(
        self,
        live: LiveSession,
        startup: Callable[[], AbstractAsyncContextManager[None]],
    ) -> Callable[[FastMCP[ServerState]], AbstractAsyncContextManager[ServerState]]:
        """Return the server's lifespan: bind at startup, then follow the checkout.

        *startup* captures the session Claude Code declared at launch.
        """
        state = self._state

        @asynccontextmanager
        async def lifespan(_mcp: FastMCP[ServerState]) -> AsyncGenerator[ServerState]:
            async with self._terminating_on_signals():
                # Bind the session Claude Code declared at launch, so the server
                # holds its tty name before the first tool call.  The variable
                # names only the starting session and goes stale on /clear; the
                # first stamped call re-points.  Absent or malformed: stay unbound.
                with RelayLifecycle.startup():
                    async with startup():
                        pass
                observer = (
                    asyncio.create_task(live.watch_enablement(state))
                    if state.checkout.follow_enablement
                    else None
                )
                if observer is not None:
                    # Said when it ends, not when the server does: nothing else
                    # awaits it, and a server can run for days without a watcher.
                    observer.add_done_callback(live.watcher_ended)
                try:
                    yield state
                finally:
                    if observer is not None:
                        observer.cancel()
                        await asyncio.gather(observer, return_exceptions=True)
                    await state.display.drain()

        return lifespan

    @staticmethod
    def _terminate(signum: int, _frame: object) -> None:
        """End the process at the kernel level on a terminating signal.

        The stdio transport reads stdin on a non-daemon worker thread that stays
        blocked with no EOF pending.  ``sys.exit()`` unwinds the event loop but
        the interpreter's shutdown then joins that thread forever, so the process
        survives the signal.  Restoring the default disposition and re-delivering
        the signal skips Python's shutdown and yields the standard 128+signum
        exit status.  biffd holds the session, so there is nothing of it to clean
        here.
        """
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    @classmethod
    @asynccontextmanager
    async def _terminating_on_signals(cls) -> AsyncGenerator[None]:
        """Install the terminating handler for the server's life, then restore."""
        previous = {sig: signal.getsignal(sig) for sig in _SIGNALS}
        for sig in _SIGNALS:
            signal.signal(sig, cls._terminate)
        try:
            yield
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)
