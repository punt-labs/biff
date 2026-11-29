"""Show what biffd says has arrived: tool descriptions, status file, spoken wall."""

from __future__ import annotations

import asyncio
import logging
from contextvars import Context
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, Self, cast, final

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_context

from biff.formatting import (
    format_remaining,
    sanitized_sender,
    terminal_safe,
)
from biff.models import UnreadSummary
from biff.server.arrivals_snapshot import ArrivalsSnapshot
from biff.server.daemon_calls import DaemonCalls
from biff.server.display_queue import DisplayItem
from biff.server.talk_description import TalkDescription
from biff.server.tools import _descriptions
from biff.server.tools._descriptions import StatusDisplay
from biff.server.tools.wall import WALL_BASE_DESCRIPTION
from biff.talk_state import PENDING_INVITE_TTL

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from fastmcp import FastMCP
    from pydantic import JsonValue

    from biff.models import WallPost
    from biff.server.mcp_link import Action, McpLink, Reply
    from biff.server.state import ServerState

__all__ = ["READ_MESSAGES_DESCRIPTION", "DaemonDescriptions"]

logger = logging.getLogger(__name__)

READ_MESSAGES_DESCRIPTION: Final = (
    "Check your inbox for new messages. Marks all as read."
)
_MAX_WALL: Final = 512  # characters of a wall that are shown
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
        "_last",
        "_lock",
        "_mcp",
        "_newest",
        "_retry",
        "_spoken",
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
    _spoken: tuple[str, str]
    _background: set[asyncio.Task[None]]
    _closed: bool
    _told: str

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
        self._spoken = ("", "")
        self._background = set()
        self._closed = False
        self._told = ""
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
            data = (await self._calls.ask("arrivals")).data
            snapshot = (
                ArrivalsSnapshot.of(cast("dict[str, object]", data))
                if isinstance(data, dict)
                else None
            )
        except (ToolError, ValueError) as exc:
            # Nothing came: keep the last good display, with what has expired
            # since taken off it, and keep the timer going.
            self._say(exc)
            await self.show(self._last, self._newest) if self._last else None
            return
        self._told = ""
        if snapshot is not None:
            await self.show(snapshot, ticket)

    def _say(self, exc: Exception) -> None:
        """Log a reply biffd gave that this client cannot read, once per cause."""
        if isinstance(exc, ValueError) and str(exc) != self._told:
            self._told = str(exc)
            logger.warning("could not read biffd's arrivals: %s", exc)
        else:
            logger.debug("could not refresh the descriptions: %s", exc)

    def open(self) -> None:
        """Draw again: a session is followed."""
        self._closed = False

    def close(self) -> None:
        """Draw nothing more, and stop the timers and tasks that would draw later."""
        self._closed = True
        for timer in (self._deadline, self._retry):
            if timer is not None:
                timer.cancel()
        self._deadline = self._retry = None
        for task in tuple(self._background):
            task.cancel()

    @staticmethod
    async def _remember_client() -> None:
        """Keep the handshake session of the client calling, to notify it later.

        A client of the legacy handshake can be told of a changed description only
        on the session it initialised; the event that changes one arrives on the
        feed, in no request, so a tool call is where the session is seen.
        """
        try:
            ctx = get_context()
        except RuntimeError:
            return  # not inside a request
        await _descriptions.handshake_delivery.capture_session(ctx.session)

    async def show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        """Show *snapshot*, unless one asked for later has been shown.

        Showing is a side effect of the channel feed and of tool calls: a failure
        to draw is logged and never ends either.
        """
        try:
            await self._show(snapshot, ticket)
        except Exception:
            logger.warning("could not show what biffd reported", exc_info=True)

    async def _show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        async with self._lock:
            if self._closed or ticket < self._newest:
                return
            self._newest = ticket
            self._last = snapshot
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
            if changed:
                await _descriptions.handshake_delivery.notify(self._state.tool_events)
            await _descriptions.handshake_delivery.flush_owed()
            self._watch_owed()
            self._speak(snapshot.wall)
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
        text = terminal_safe(wall.text)[:_MAX_WALL]
        sender = sanitized_sender(wall.from_user, wall.from_tty)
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
            f"[WALL] {text} — {sender}, expires in "
            f"{format_remaining(wall.expires_at)}. Use wall(clear=True) to remove."
        )

    def _speak(self, wall: WallPost | None) -> None:
        """Voice a new wall through vox; a countdown change is not a new wall."""
        if wall is None or wall.is_expired:
            self._spoken = ("", "")
            return
        key = (wall.text, wall.posted_at.isoformat())
        if key == self._spoken:
            return
        self._spoken = key
        StatusDisplay.speak(wall)

    def _write_status(self, snapshot: ArrivalsSnapshot) -> None:
        """Write the status file the status line reads."""
        state = self._state
        if state.unread_path is None:
            return
        StatusDisplay.write(
            state,
            UnreadSummary(count=snapshot.unread),
            biff_enabled=snapshot.mesg_on,
            plan=snapshot.plan,
            tty_name=snapshot.tty_name or _descriptions.get_tty_name(),
        )

    def _arm(self, snapshot: ArrivalsSnapshot) -> None:
        """Show again when the wall expires or a listed invite may have expired.

        Nothing would clear either: biffd sends no event for an expiry.  A wall's
        end is known; an invite's is biffd's (``PENDING_INVITE_TTL`` after it was
        queued, so no later than that after it was first listed), when biffd is
        asked again.
        """
        if self._deadline is not None:
            self._deadline.cancel()
            self._deadline = None
        wall = snapshot.wall
        waits = [PENDING_INVITE_TTL] if snapshot.invites else []
        if wall is not None and not wall.is_expired:
            waits.append((wall.expires_at - datetime.now(UTC)).total_seconds())
        if waits:
            self._deadline = asyncio.get_running_loop().call_later(
                max(min(waits), _MIN_WAIT), self._expired
            )

    def _expired(self) -> None:
        """Show again what has run out: ask biffd for invites, else re-render."""
        self._deadline = None
        last = self._last
        if last is None:
            return
        if last.invites:
            self._spawn(self.refresh())
        else:
            # The snapshot held, drawn again as of now: no ticket of its own, so
            # an answer asked for earlier and newer in content is not dropped.
            self._spawn(self.show(last, self._newest))

    def _watch_owed(self) -> None:
        """Retry a list-changed notification the client was not ready for."""
        if self._retry is not None:
            self._retry.cancel()
            self._retry = None
        wait = _descriptions.handshake_delivery.seconds_until_retry()
        if wait is not None:
            self._retry = asyncio.get_running_loop().call_later(
                max(wait, _MIN_WAIT), self._flush
            )

    def _flush(self) -> None:
        self._retry = None
        self._spawn(self._send_owed())

    async def _send_owed(self) -> None:
        await _descriptions.handshake_delivery.flush_owed()
        self._watch_owed()

    def _spawn(self, work: Coroutine[object, object, None]) -> None:
        # A fresh context: a timer set inside a request would otherwise carry that
        # request, and a notification sent from it would go to a call that is over.
        task = asyncio.create_task(work, context=Context())
        self._background.add(task)
        task.add_done_callback(self._background.discard)
