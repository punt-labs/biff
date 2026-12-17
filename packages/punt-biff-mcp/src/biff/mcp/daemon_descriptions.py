"""Show what biffd says has arrived: tool descriptions, status file, spoken wall."""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Self, cast, final

from fastmcp.exceptions import ToolError

from biff.client.display_queue import DisplayItem
from biff.mcp.arrivals_snapshot import ArrivalsSnapshot
from biff.mcp.background_work import BackgroundWork
from biff.mcp.biffd_refused import BiffdRefusedError
from biff.mcp.daemon_calls import DaemonCalls
from biff.mcp.handshake_delivery import HandshakeDelivery
from biff.mcp.invite_clock import InviteClock
from biff.mcp.process_session import PROCESS_SESSION
from biff.mcp.talk_description import TalkDescription
from biff.mcp.wall_description import WALL_BASE_DESCRIPTION, WallDescription

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from fastmcp import FastMCP
    from pydantic import JsonValue

    from biff.mcp.mcp_link import Action, McpLink, Reply
    from biff.mcp.state import ServerState

__all__ = ["READ_MESSAGES_DESCRIPTION", "DaemonDescriptions"]

logger = logging.getLogger(__name__)

READ_MESSAGES_DESCRIPTION: Final = (
    "Check your inbox for new messages. Marks all as read."
)
_MIN_WAIT: Final = 0.05  # a wall already due never spins the timer


@final
class _HandshakeRetry:
    """Retries a list-changed notification the client was not ready for."""

    __slots__ = ("_retry", "_work")

    _retry: asyncio.TimerHandle | None
    _work: BackgroundWork

    def __new__(cls, work: BackgroundWork) -> Self:
        """Retry through *work*, which stops them when the session closes."""
        self = super().__new__(cls)
        self._retry = None
        self._work = work
        return self

    def watch(self) -> None:
        """Schedule the retry if a notification is owed, replacing any pending one."""
        self.cancel()
        wait = HandshakeDelivery.for_process().seconds_until_retry()
        if wait is not None:
            self._retry = asyncio.get_running_loop().call_later(
                max(wait, _MIN_WAIT), self._flush
            )

    def cancel(self) -> None:
        """Drop the pending retry."""
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None

    def _flush(self) -> None:
        self._retry = None
        self._work.run(self._send_owed())

    async def _send_owed(self) -> None:
        await HandshakeDelivery.for_process().flush_owed()
        self.watch()


@final
class _SessionName:
    """The name the user gave the session, kept until biffd's row shows it."""

    __slots__ = ("_renamed",)

    _renamed: str

    def __new__(cls) -> Self:
        """Start with no rename."""
        self = super().__new__(cls)
        self._renamed = ""
        return self

    def remember(self, name: str) -> None:
        """Hold *name* until biffd's row shows it."""
        self._renamed = name

    def forget(self) -> None:
        """Drop a held rename."""
        self._renamed = ""

    def of(self, snapshot: ArrivalsSnapshot) -> str:
        """Return the session's name: the user's rename until biffd's row shows it."""
        if self._renamed and snapshot.tty_name == self._renamed:
            self._renamed = ""
        return self._renamed or snapshot.tty_name or PROCESS_SESSION.tty_name


@final
class _RefreshWarning:
    """Warns of a failure to refresh once per cause, until a refresh succeeds."""

    __slots__ = ("_told",)

    _told: str

    def __new__(cls) -> Self:
        """Start with nothing said."""
        self = super().__new__(cls)
        self._told = ""
        return self

    def say(self, exc: Exception) -> None:
        """Log *exc* unless its cause was the last one said."""
        # Said as the account gives it: a refusal's message can name another user.
        why = BiffdRefusedError.account(exc).why
        if why != self._told:
            self._told = why
            logger.warning("could not refresh the descriptions: %s", why)

    def clear(self) -> None:
        """Forget the last cause, so the next failure is said again."""
        self._told = ""


@final
class DaemonDescriptions:
    """Keeps the three tool descriptions and the status file as biffd reports.

    biffd holds the session, so what has arrived is read from its ``arrivals``
    snapshot, never from a relay of this process: the unread count on
    ``read_messages``, the wall on ``wall``, an invite or a talk line on ``talk``,
    and the status file the status line reads.  A snapshot comes from the channel
    feed (each event biffd pushes) and from :meth:`refresh` (after a tool call).
    A snapshot asked for earlier than one already shown is dropped, so an answer
    that crossed a newer one on another connection never shows older news.
    """

    __slots__ = (
        "_calls",
        "_deadline",
        "_epoch",
        "_handshake",
        "_invites",
        "_last",
        "_lock",
        "_mcp",
        "_name",
        "_newest",
        "_state",
        "_status_told",
        "_ticket",
        "_warning",
        "_work",
    )

    _mcp: FastMCP[ServerState]
    _state: ServerState
    _calls: DaemonCalls
    _lock: asyncio.Lock
    _ticket: int
    _newest: int
    _last: ArrivalsSnapshot | None
    _deadline: asyncio.TimerHandle | None
    _handshake: _HandshakeRetry
    _work: BackgroundWork
    _epoch: int
    _warning: _RefreshWarning
    _status_told: bool
    _name: _SessionName
    _invites: InviteClock

    def __new__(
        cls, mcp: FastMCP[ServerState], state: ServerState, link: McpLink
    ) -> Self:
        """Show the arrivals of *state*'s session on *mcp*'s tools, via *link*."""
        self = super().__new__(cls)
        self._mcp = mcp
        self._state = state
        self._calls = DaemonCalls(state, link)
        self._lock = asyncio.Lock()
        self._ticket = 0
        self._newest = 0
        self._last = None
        self._deadline = None
        self._work = BackgroundWork()
        self._handshake = _HandshakeRetry(self._work)
        self._epoch = 0
        self._warning = _RefreshWarning()
        self._status_told = False
        self._name = _SessionName()
        self._invites = InviteClock()
        return self

    async def tty_name(self) -> str:
        """Return the tty name biffd gave the session; ToolError if biffd refuses us."""
        data = (await self._calls.ask("status")).data
        name = data.get("tty_name", "") if isinstance(data, dict) else None
        if not isinstance(name, str):
            if not self._status_told:
                self._status_told = True
                # Name what is wrong: the reply when it is no object, else the name.
                wrong = type(data if name is None else name).__name__
                logger.warning(
                    "biffd's status reply carries no readable tty name (got %s); "
                    "the session stays unnamed",
                    wrong,
                )
            return ""
        self._status_told = False
        return name

    async def ask(self, method: str, **params: JsonValue) -> Reply:
        """Run *method* for the current session at biffd; see ``DaemonCalls.ask``."""
        return await self._calls.ask(method, **params)

    async def read(self, then: Action) -> Reply:
        """Read the session's mail at biffd; see ``DaemonCalls.read``."""
        return await self._calls.read(then)

    def ticket(self) -> int:
        """Return the number of a request about to be made, for :meth:`show`."""
        self._ticket += 1
        return self._ticket

    async def refresh(self) -> None:
        """Ask biffd what has arrived and show it.

        Best-effort: it runs after a tool's own work, and a biffd that cannot be
        asked fails the next tool call in words of its own, so the descriptions
        are left as they were.
        """
        ticket = self.ticket()
        await BackgroundWork.remember_client()
        try:
            data = (await self._calls.look("arrivals")).data
            if not isinstance(data, dict):
                msg = f"biffd's arrivals are not an object: {type(data).__name__}"
                raise ValueError(msg)
            snapshot = ArrivalsSnapshot.of(cast("dict[str, object]", data))
        except (ToolError, ValueError) as exc:
            # Nothing readable came: keep the last good display, with what has
            # expired since taken off it, and keep the timer going.
            self._warning.say(exc)
            await self._rerender()
            return
        self._warning.clear()
        await self.show(snapshot, ticket)

    def renamed(self, name: str) -> None:
        """Remember a name the user gave the session, until biffd's row shows it."""
        self._name.remember(name)

    def open(self) -> None:
        """Draw again: a session is followed, and nothing of the last one is kept."""
        self._forget()
        self._work.open()

    def close(self) -> None:
        """Draw nothing more, and stop the timers and tasks that would draw later."""
        self._forget()
        self._work.close()

    def _forget(self) -> None:
        """Drop what was held of a session: its snapshot, timers and what was said."""
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None
        self._handshake.cancel()
        self._work.cancel()
        self._last = None
        self._warning.clear()
        self._name.forget()
        self._state.display.announce(None)
        self._invites.forget()
        self._epoch += 1  # a show still drawing the old session stops at its next step
        self._newest = self._ticket + 1  # and an answer asked for before is dropped

    async def show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        """Show *snapshot*, unless one asked for later has been shown.

        Showing is a side effect of the channel feed and of tool calls: a failure
        to draw is logged and never ends either.
        """
        try:
            await self._show(snapshot, ticket)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            RuntimeError,
            ToolError,
        ) as exc:
            logger.warning("could not show what biffd reported: %s", type(exc).__name__)

    async def _show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        async with self._lock:
            if self._work.closed or ticket < self._newest:
                return
            self._newest = ticket
            self._last = snapshot
            epoch = self._epoch
            self._invites.see(snapshot.invites)
            shown = {
                "read_messages": self._inbox(snapshot),
                "wall": self._wall(snapshot),
                "talk": TalkDescription.of_snapshot(snapshot),
            }
            changed = False
            for name, text in shown.items():
                tool = await self._mcp.get_tool(name)
                if tool is not None and tool.description != text:
                    tool.description = text
                    changed = True
            if epoch != self._epoch:
                return  # a new session began while this one was drawn: draw no more
            if changed:
                await HandshakeDelivery.for_process().notify(self._state.tool_events)
            await HandshakeDelivery.for_process().flush_owed()
            self._handshake.watch()
            self._state.display.announce(snapshot.wall)
            self._write_status(snapshot)
            self._arm(snapshot)

    @staticmethod
    def _inbox(snapshot: ArrivalsSnapshot) -> str:
        if snapshot.unread == 0:
            return READ_MESSAGES_DESCRIPTION
        return f"Check messages ({snapshot.unread} unread). Marks all as read."

    def _wall(self, snapshot: ArrivalsSnapshot) -> str:
        """Return the ``wall`` description, and keep the status line's wall in step."""
        queue = self._state.display_queue
        wall = snapshot.wall
        if wall is None or wall.is_expired:
            queue.remove_by_kind("wall")
            return WALL_BASE_DESCRIPTION
        shown = WallDescription(wall)
        seconds = (wall.expires_at - datetime.now(UTC)).total_seconds()
        queue.add(
            DisplayItem(
                kind="wall",
                text=shown.line,
                source_key=f"wall:{wall.posted_at.isoformat()}",
            ),
            lifetime=max(0.0, seconds),
        )
        return shown.description

    def _write_status(self, snapshot: ArrivalsSnapshot) -> None:
        """Write the status file the status line reads."""
        state = self._state
        if state.unread_path is None:
            return
        state.display.write(state, snapshot, self._name.of(snapshot))

    def _arm(self, snapshot: ArrivalsSnapshot) -> None:
        """Show again at the earliest end among the wall and the listed invites.

        Nothing would clear either: biffd sends no event for an expiry.  A wall's
        end is known.  An invite's is ``PENDING_INVITE_TTL`` after biffd queued it,
        so no later than that after it was first listed here; it is kept per
        invite, so mail arriving meanwhile does not start the wait again.
        """
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None
        wall = snapshot.wall
        wall_wait = (
            math.inf
            if wall is None or wall.is_expired
            else (wall.expires_at - datetime.now(UTC)).total_seconds()
        )
        soonest = min(self._invites.wait(), wall_wait)
        if soonest < math.inf:  # nothing to wait for: nothing is scheduled
            self._deadline = asyncio.get_running_loop().call_later(
                max(soonest, _MIN_WAIT), self._expired
            )

    def _expired(self) -> None:
        """Show again what has run out: ask biffd while invites are listed."""
        self._deadline = None
        last = self._last
        if last is not None:
            self.run_later(self.refresh() if last.invites else self._rerender())

    async def _rerender(self) -> None:
        """Draw the held snapshot as of now: expired invites and wall are gone.

        Takes no ticket of its own, so an answer asked for earlier and newer in
        content is not dropped for it.
        """
        last = self._last
        if last is None:
            return
        live = self._invites.live(last.invites)
        await self.show(replace(last, invites=live), self._newest)

    def run_later(self, work: Coroutine[object, object, None]) -> None:
        """Run *work* in the background, apart from the calling request.

        A closed session draws nothing more, so *work* is closed unstarted.
        """
        self._work.run(work)
