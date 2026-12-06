"""FastMCP application factory.

``create_server`` builds the FastMCP instance a session talks to.  biffd holds
the session: it registers presence, keeps the row alive and releases it, so
this process only binds to the session its caller declares and asks biffd for
the tty name it gave it.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from collections.abc import AsyncGenerator
from contextlib import AbstractAsyncContextManager, ExitStack, asynccontextmanager
from typing import TYPE_CHECKING, Final, Self

from fastmcp.exceptions import ToolError

from biff.server.caller_middleware import CheckoutMiddleware
from biff.server.caller_policy import CallerPolicy
from biff.server.channel_server import ChannelServer
from biff.server.daemon_calls import BiffdRefusedError
from biff.server.process_session import PROCESS_SESSION
from biff.server.relay_lifecycle import RelayLifecycle
from biff.server.server_instructions import SERVER_INSTRUCTIONS
from biff.server.session_capture import SessionCaptureMiddleware
from biff.server.state import ServerState
from biff.server.tools import register_all_tools

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from biff.caller_identity import CallerIdentity

logger = logging.getLogger(__name__)

_SIGNALS = (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)

UNNAMED_AFTER_CALLS: Final = 5
"""Calls a session may make before an unnamed tty is worth a log line."""


def _terminate(signum: int, _frame: object) -> None:
    """End the process at the kernel level on a terminating signal.

    The stdio transport reads stdin on a non-daemon worker thread that stays
    blocked with no EOF pending.  ``sys.exit()`` unwinds the event loop but the
    interpreter's shutdown then joins that thread forever, so the process
    survives the signal.  Restoring the default disposition and re-delivering
    the signal skips Python's shutdown and yields the standard 128+signum exit
    status.  biffd holds the session, so there is nothing of it to clean here.
    """
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)


@asynccontextmanager
async def _terminating_on_signals() -> AsyncGenerator[None]:
    """Install the terminating handler for the server's life, then restore."""
    previous = {sig: signal.getsignal(sig) for sig in _SIGNALS}
    for sig in _SIGNALS:
        signal.signal(sig, _terminate)
    try:
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


class _LiveSession:
    """The binding of this process to the session its caller declares.

    biffd holds the session's presence row.  :meth:`attach` binds the state to
    the declared session and asks biffd for its tty name; :meth:`_detach`
    forgets it when the session changes or the checkout is switched off.
    """

    _attached: bool
    # Whether the session's tty name has come from biffd, and the last
    # cause biffd gave for not accepting it (logged once).
    _named: bool
    _refusal: str
    # Calls that left the session without a name from biffd; said once.
    _unnamed: int
    # Calls run inside ``call``; a re-point waits for the running ones to
    # finish and holds new ones back, so a tool never sees its session
    # change underneath it.
    _gate: asyncio.Condition
    _in_flight: int
    _repointing: bool
    _last_caller: CallerIdentity | None

    def __new__(cls) -> Self:
        """Return a binding that is attached to no session."""
        self = super().__new__(cls)
        self._attached = False
        self._named = False
        self._refusal = ""
        self._unnamed = 0
        self._gate = asyncio.Condition()
        self._in_flight = 0
        self._repointing = False
        self._last_caller = None
        return self

    @asynccontextmanager
    async def call(
        self,
        state: ServerState,
        caller: CallerIdentity,
    ) -> AsyncGenerator[None]:
        """Run one tool call pointed at *caller*'s session, start to finish.

        The markers are read once per call, here, after the call has waited its
        turn; every reader inside the call, the middleware and the tools
        included, answers with that reading.
        """
        with ExitStack() as pin:
            async with self._gate:
                await self._gate.wait_for(lambda: not self._repointing)
                self._last_caller = caller
                off = pin.enter_context(state.checkout.pinned())
                if self._must_repoint(state, caller, off=off):
                    self._repointing = True
                    try:
                        if self._in_flight:
                            await self._gate.wait_for(lambda: self._in_flight == 0)
                            # The markers may have changed while it waited: the
                            # call acts on, and answers with, them as they are now.
                            off = state.checkout.renewed()
                        if off and state.checkout.follow_enablement:
                            await self._detach(state)
                        else:
                            await self.attach(state, caller, off=off)
                    finally:
                        self._repointing = False
                        self._gate.notify_all()
                self._in_flight += 1
            try:
                yield
            finally:
                async with self._gate:
                    self._in_flight -= 1
                    self._gate.notify_all()

    def _must_repoint(
        self, state: ServerState, caller: CallerIdentity, *, off: bool
    ) -> bool:
        other = state.bound_session_id != caller.session_id
        if off:
            return self._attached or (not state.checkout.follow_enablement and other)
        return other or not self._attached or not self._named

    async def attach(
        self, state: ServerState, caller: CallerIdentity, *, off: bool
    ) -> None:
        """Bind *state* to *caller*'s session and take biffd's name for it.

        *off* is the caller's one reading of the checkout for this decision.

        Runs with no call in flight: from :meth:`call` or at startup.
        """
        if state.bound_session_id != caller.session_id:
            self._unnamed = 0
            # /clear or resume changed session_id in place: forget the old
            # session before the server is pointed at the new one.
            await self._detach(state)
        state.bind(caller.routing, off=off)
        if not off:
            await self._take_name(state)
            self._attached = True

    @staticmethod
    def watcher_ended(task: asyncio.Task[None]) -> None:
        """Log what ended the checkout watcher, unless the server cancelled it."""
        if task.cancelled() or (exc := task.exception()) is None:
            return
        account = BiffdRefusedError.account(exc)
        logger.error(
            "the checkout watcher ended with %s",
            account.why,
            exc_info=account.trace,
        )

    async def watch_enablement(self, state: ServerState) -> None:
        """Attach or detach when the checkout changes activation.

        A failure that repeats every pass is logged once per distinct cause, and
        again after a pass that succeeds.
        """
        told = ""
        while True:
            await asyncio.sleep(2)
            async with self._gate:
                if self._in_flight or self._repointing:
                    continue
                try:
                    await self._sync_activation(state)
                except Exception as exc:
                    account = BiffdRefusedError.account(exc)
                    if account.why != told:
                        told = account.why
                        # biffd's words can name another user: say only why.
                        logger.error(
                            "Could not reconcile checkout activation: %s",
                            account.why,
                            exc_info=account.trace,
                        )
                else:
                    told = ""

    async def _sync_activation(self, state: ServerState) -> None:
        off = state.checkout.off
        if off:
            await self._detach(state)
        elif not self._attached and self._last_caller is not None:
            await self.attach(state, self._last_caller, off=off)

    async def _detach(self, state: ServerState) -> None:
        """Forget the attached session here; biffd keeps its row and files.

        Nothing runs in this process for it (the channel feed follows the session
        and is stopped by the activation hook), so only the bookkeeping resets.
        """
        self._unnamed = 0
        if not self._attached:
            return
        # First, so a detach that fails halfway still leaves no name behind.
        PROCESS_SESSION.set_tty_name("")  # the old name is not the next one's
        self._named = False  # the next attach asks biffd for the name again
        self._attached = False
        if state.checkout.follow_enablement:
            try:
                if state.activation_detached is not None:
                    await state.activation_detached()
                else:
                    await state.emitter.reset()
            finally:
                object.__setattr__(state, "bound_session_id", None)

    async def _take_name(self, state: ServerState) -> None:
        """Give the session the tty name biffd gave it.

        biffd registered the session and keeps its row, so nothing registers,
        heartbeats, reaps or releases here, and this process opens no relay
        connection: the tool descriptions and the status file come from biffd's
        snapshots, through the channel feed.  The tty name is biffd's to give,
        and is asked again for every new session.

        Raises:
            BiffdRefusedError: biffd gave this process no answer (it refused,
                is not installed, or is not running), so the call fails once with
                the reason; the next call asks again.
        """
        if not self._named:
            try:
                name = await state.biffd_tty_name()
            except ToolError as exc:
                failure = BiffdRefusedError.account(exc)
                if failure.why != self._refusal:  # once per cause, until one succeeds
                    self._refusal = failure.why
                    self._say_unanswered(
                        refused=failure.refused, why=failure.why, trace=failure.trace
                    )
                raise BiffdRefusedError(str(exc)) from exc
            self._refusal = ""
            if name:  # no row yet answers "": never name it, ask again next call
                PROCESS_SESSION.set_tty_name(name)
                self._named = True
                self._unnamed = 0
            else:
                self._unnamed += 1
                if self._unnamed == UNNAMED_AFTER_CALLS:
                    logger.warning(
                        "biffd has given this session no tty name after %d calls",
                        UNNAMED_AFTER_CALLS,
                    )

    @staticmethod
    def _say_unanswered(
        *, refused: bool, why: str, trace: BaseException | None
    ) -> None:
        """Log that biffd gave no tty name, and why."""
        if refused:
            # biffd's own log keeps the full reason for its operator.
            logger.warning(
                "biffd has not accepted this session (%s); biffd's log has the reason",
                why,
            )
        else:
            # Built here: biffd never saw the call, so this is where the cause is.
            logger.warning(
                "could not ask biffd for this session's tty name: %s",
                why,
                exc_info=trace,
            )


def create_server(
    state: ServerState, *, default_caller: CallerIdentity | None = None
) -> ChannelServer[ServerState]:
    """Create the FastMCP server for *state*, with its local tools registered.

    The messaging tools are biffd's: ``McpAssembly.answer_from`` adds them.

    Args:
        state: The process configuration and session resources.
        default_caller: Explicit launch identity for unstamped calls and startup.
    """
    live = _LiveSession()

    @asynccontextmanager
    async def lifespan(_mcp: FastMCP[ServerState]) -> AsyncGenerator[ServerState]:
        async with _terminating_on_signals():
            # Bind the session Claude Code declared at launch, so the server
            # holds its tty name before the first tool call.  The variable
            # names only the starting session and goes stale on /clear; the
            # first stamped call re-points.  Absent or malformed: stay unbound.
            with RelayLifecycle.startup():
                async with startup_policy.startup():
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

    mcp = ChannelServer[ServerState](
        "biff",
        instructions=SERVER_INSTRUCTIONS,
        lifespan=lifespan,
    )

    def accept_caller(
        caller: CallerIdentity,
    ) -> AbstractAsyncContextManager[None]:
        return live.call(state, caller)

    startup_policy = CallerPolicy(accept_caller, default_caller)
    policy = CallerPolicy(
        lambda caller: RelayLifecycle.tool_call(accept_caller(caller)), default_caller
    )
    mcp.configure_transport(
        state.tool_events, SessionCaptureMiddleware(), policy, state.checkout.reserved
    )
    if state.checkout.follow_enablement:
        mcp.add_middleware(CheckoutMiddleware(state))
    mcp.attach_emitter(state.emitter)
    register_all_tools(mcp, state)
    return mcp
