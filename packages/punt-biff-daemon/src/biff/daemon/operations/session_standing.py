"""The facts of a session that a snapshot carries beside what arrived."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Self, final

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.daemon.operations.sessions import Session

__all__ = ["SessionStanding"]

logger = logging.getLogger(__name__)


@final
class SessionStanding:
    """The mesg and plan of the session's row, and where its talk stands."""

    __slots__ = ("_session",)

    _unrowed: ClassVar[set[str]] = set()
    """Sessions already reported as having no row, so each is said once."""

    _session: Session

    def __new__(cls, session: Session) -> Self:
        """Read the standing of *session*."""
        self = super().__new__(cls)
        self._session = session
        return self

    async def facts(self) -> dict[str, JsonValue]:
        """Return the user, ``mesg``, ``plan``, ``tty_name`` and the talk's standing.

        An absent row is not off, so events are not held for it; that is said once
        per session, since nothing else would show it.
        """
        ctx = self._session.context
        row = await ctx.relay.get_session(ctx.session_key)
        if row is None and ctx.session_key not in SessionStanding._unrowed:
            SessionStanding._unrowed.add(ctx.session_key)
            logger.warning(
                "session %s has no session row; mesg is reported on, so events "
                "are not held",
                ctx.session_key,
            )
        return {
            "user": ctx.user,
            "mesg": True if row is None else row.biff_enabled,
            "plan": "" if row is None else row.plan,
            "tty_name": "" if row is None else row.tty_name,
            "phase": ctx.talk.phase.name.lower(),
            "partner": ctx.talk.peer.user,
            "partner_tty": ctx.talk.peer.tty,
        }
