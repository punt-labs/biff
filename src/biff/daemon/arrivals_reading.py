"""What has arrived for a session, read without marking anything read."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from biff._formatting import terminal_safe
from biff.commands._result import CommandResult
from biff.daemon.session_standing import SessionStanding

if TYPE_CHECKING:
    from biff.daemon.params import Params
    from biff.daemon.session_verbs import SessionVerbs
    from biff.daemon.sessions import Session

__all__ = ["ArrivalsReading"]


@final
class ArrivalsReading:
    """The mark, the unread count, the wall and the talk traffic of one session.

    Every read here is of what is true now, and none marks mail read: only the
    user's own ``read`` does (``notification-mail-event.tex``,
    ``unreadN + readN = arrivedN``).  The unread count is the relay's plus the
    mail the daemon holds, because a consuming relay no longer lists mail that was
    fetched and not yet delivered.
    """

    __slots__ = ("_session",)

    _session: Session

    def __new__(cls, session: Session) -> Self:
        """Read the arrivals of *session*."""
        self = super().__new__(cls)
        self._session = session
        return self

    def standing(self) -> SessionStanding:
        """Return the session's own facts, which a snapshot carries too."""
        return SessionStanding(self._session)

    async def mark(self) -> int:
        """Return the relay's high-water mark of the session's inbox."""
        ctx = self._session.context
        return await ctx.relay.inbox_high_water(ctx.session_key)

    async def unread(self) -> int:
        """Return the unread count: the relay's, plus the mail the daemon holds."""
        ctx = self._session.context
        summary = await ctx.relay.get_unread_summary(ctx.session_key)
        return summary.count + len(self._session.outbox)

    def talk(self) -> tuple[list[dict[str, str]], int, int]:
        """Return the live invites, the frames queued, and the lines among them.

        The queue holds invites, accepts and ends as well as lines, so a client
        that wants to know whether a line waits needs the third number.

        An invite is live from the moment it is queued, before talk_read drains it.
        """
        queued, pending = self._session.context.talk.peek()
        live = {(terminal_safe(i.user), terminal_safe(i.tty)) for i in pending.values()}
        live |= {
            (terminal_safe(n.nfrom), terminal_safe(n.nfrom_tty))
            for n in queued
            if n.is_invite
        }
        listed = [{"from": user, "tty": tty} for user, tty in sorted(live)]
        lines = sum(1 for n in queued if n.ntype == "message")
        return listed, len(queued), lines

    @staticmethod
    async def handle(
        session: Session, _verbs: SessionVerbs, p: Params
    ) -> CommandResult:
        """Answer ``arrivals``: the snapshot a client starts from, or checks against."""
        p.done()
        reading = ArrivalsReading(session)

        # The mark and the count are one chain; the wall and the session's facts
        # need neither, so all three run at once: each read is a round trip.
        async def marked_count() -> tuple[int, int]:
            return await reading.mark(), await reading.unread()

        (mark, unread), wall, facts = await asyncio.gather(
            marked_count(),
            session.context.relay.get_wall(),
            reading.standing().facts(),
        )
        invites, talk_pending, talk_lines = reading.talk()
        data = {
            "mark": mark,
            "unread": unread,
            "wall": None if wall is None else wall.model_dump(mode="json"),
            "invites": invites,
            "talk_pending": talk_pending,
            "talk_lines": talk_lines,
            **facts,
        }
        return CommandResult(text=f"unread: {unread}", json_data=data)
