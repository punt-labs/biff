"""Show what biffd says has arrived: tool descriptions, status file, spoken wall."""

from __future__ import annotations

import asyncio
import logging
import math
from contextvars import Context
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Self, cast, final

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context

from biff.formatting import (
    format_remaining,
    terminal_safe,
)
from biff.models import UnreadSummary
from biff.sender_text import SenderText
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.display_queue import DisplayItem
from biff.server.invite_clock import InviteClock
from biff.server.process_session import PROCESS_SESSION
from biff.server.talk_description import TalkDescription
from biff.server.wall_description import WALL_BASE_DESCRIPTION

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from fastmcp import FastMCP
    from mcp.server.session import ServerSession
    from pydantic import JsonValue

    from biff.server.mcp_link import Action, McpLink, Reply
    from biff.server.state import ServerState

__all__ = ["READ_MESSAGES_DESCRIPTION", "DaemonDescriptions"]

logger = logging.getLogger(__name__)

READ_MESSAGES_DESCRIPTION: Final = (
    "Check your inbox for new messages. Marks all as read."
)
_MIN_WAIT: Final = 0.05  # a wall already due never spins the timer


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
        "_background",
        "_calls",
        "_closed",
        "_deadline",
        "_epoch",
        "_invites",
        "_last",
        "_lock",
        "_mcp",
        "_newest",
        "_rename",
        "_retry",
        "_state",
        "_ticket",
        "_told",
    )

    _mcp: FastMCP[ServerState]
    _state: ServerState
    _calls: DaemonCalls
    _lock: asyncio.Lock
    _ticket: int
    _newest: int
    _last: ArrivalsSnapshot | None
    _deadline: asyncio.TimerHandle | None
    _retry: asyncio.TimerHandle | None
    _background: set[asyncio.Task[None]]
    _closed: bool
    _epoch: int
    _told: str
    _rename: str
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
        self._retry = None
        self._background = set()
        self._closed = False
        self._epoch = 0
        self._told = ""
        self._rename = ""
        self._invites = InviteClock()
        return self

    async def tty_name(self) -> str:
        """Return the tty name biffd gave the session; ToolError if biffd refuses us."""
        data = (await self._calls.ask("status")).data
        return str(data.get("tty_name", "")) if isinstance(data, dict) else ""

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
        await self._remember_client()
        try:
            data = (await self._calls.look("arrivals")).data
            snapshot = (
                ArrivalsSnapshot.of(cast("dict[str, object]", data))
                if isinstance(data, dict)
                else None
            )
        except (ToolError, ValueError) as exc:
            # Nothing readable came: keep the last good display, with what has
            # expired since taken off it, and keep the timer going.
            self._say(exc)
            await self._rerender()
            return
        self._told = ""
        if snapshot is not None:
            await self.show(snapshot, ticket)

    def _say(self, exc: Exception) -> None:
        """Warn of a failure to refresh, once per cause until a refresh succeeds."""
        if str(exc) != self._told:
            self._told = str(exc)
            logger.warning("could not refresh the descriptions: %s", exc)

    def renamed(self, name: str) -> None:
        """Remember a name the user gave the session, until biffd's row shows it."""
        self._rename = name

    def open(self) -> None:
        """Draw again: a session is followed, and nothing of the last one is kept."""
        self._forget()
        self._closed = False

    def close(self) -> None:
        """Draw nothing more, and stop the timers and tasks that would draw later."""
        self._forget()
        self._closed = True

    def _forget(self) -> None:
        """Drop what was held of a session: its snapshot, timers and what was said."""
        for timer in (self._deadline, self._retry):
            if timer is not None:
                timer.cancel()
        self._deadline = self._retry = None
        for task in tuple(self._background):
            task.cancel()
        self._last = None
        self._told = ""
        self._rename = ""
        self._state.display.announce(None)
        self._invites.forget()
        self._epoch += 1  # a show still drawing the old session stops at its next step
        self._newest = self._ticket + 1  # and an answer asked for before is dropped

    @staticmethod
    def _caller() -> ServerSession | None:  # None: not inside a request
        """Return the session of the request being served, if one is."""
        try:
            return get_context().session
        except RuntimeError:
            return None

    @classmethod
    async def _remember_client(cls, caller: ServerSession | None = None) -> None:
        """Keep the handshake session of the client calling, to notify it later.

        A client of the legacy handshake can be told of a changed description only
        on the session it initialised; the event that changes one arrives on the
        feed, in no request, so a tool call is where the session is seen.  Work
        run later passes the *caller* it saw, since it runs in no request.
        """
        session = caller or cls._caller()
        if session is not None:
            await PROCESS_SESSION.handshake_delivery.capture_session(session)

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
            if self._closed or ticket < self._newest:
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
                await PROCESS_SESSION.handshake_delivery.notify(self._state.tool_events)
            await PROCESS_SESSION.handshake_delivery.flush_owed()
            self._watch_owed()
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
        # The wall's text and sender are another session's words: no terminal
        # escapes, and one bound on the sender however long its parts are.
        text = terminal_safe(wall.text)
        sender = SenderText.sender(wall.from_user, wall.from_tty)
        seconds = (wall.expires_at - datetime.now(UTC)).total_seconds()
        queue.add(
            DisplayItem(
                kind="wall",
                text=f"{sender}: {text}",
                source_key=f"wall:{wall.posted_at.isoformat()}",
                expires_at=queue.expires_from_now(max(0.0, seconds)),
            )
        )
        return (
            f"[WALL] {SenderText.body(wall.text)} — {sender}, "
            "expires in "
            f"{format_remaining(wall.expires_at)}. Use wall(clear=True) to remove."
        )

    def _write_status(self, snapshot: ArrivalsSnapshot) -> None:
        """Write the status file the status line reads."""
        state = self._state
        if state.unread_path is None:
            return
        state.display.write(
            state,
            UnreadSummary(count=snapshot.unread),
            biff_enabled=snapshot.mesg_on,
            plan=snapshot.plan,
            tty_name=self._name(snapshot),
        )

    def _name(self, snapshot: ArrivalsSnapshot) -> str:
        """Return the session's name: the user's rename until biffd's row shows it."""
        if self._rename and snapshot.tty_name == self._rename:
            self._rename = ""
        return self._rename or snapshot.tty_name or PROCESS_SESSION.tty_name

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

    def _watch_owed(self) -> None:
        """Retry a list-changed notification the client was not ready for."""
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None
        wait = PROCESS_SESSION.handshake_delivery.seconds_until_retry()
        if wait is not None:
            self._retry = asyncio.get_running_loop().call_later(
                max(wait, _MIN_WAIT), self._flush
            )

    def _flush(self) -> None:
        self._retry = None
        self.run_later(self._send_owed())

    async def _send_owed(self) -> None:
        await PROCESS_SESSION.handshake_delivery.flush_owed()
        self._watch_owed()

    def run_later(self, work: Coroutine[object, object, None]) -> None:
        """Run *work* in the background, apart from the calling request.

        A tool whose reply carries what biffd took off the session refreshes
        this way: awaited, a cancelled refresh would lose the reply, and biffd
        cannot give it again.  The calling client is still kept, as an awaited
        refresh would keep it.  A closed session draws nothing more, so *work*
        is closed unstarted.
        """
        if self._closed:
            work.close()
            return
        # A fresh context: a timer set inside a request would otherwise carry that
        # request, and a notification sent from it would go to a call that is over.
        later = self._after(self._caller(), work)
        task = asyncio.create_task(later, context=Context())
        self._background.add(task)
        task.add_done_callback(self._background.discard)
        # However the task ends -- even cancelled by a close before its first
        # step -- *work* is closed; closing work that ran is a no-op.
        task.add_done_callback(lambda _task: work.close())

    @classmethod
    async def _after(
        cls,
        caller: ServerSession | None,  # None: run_later was called in no request
        work: Coroutine[object, object, None],
    ) -> None:
        """Keep *caller*, then run *work*."""
        await cls._remember_client(caller)
        await work
