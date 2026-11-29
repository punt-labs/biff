"""Find the session a ``user:tty`` address names among a list of sessions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Sequence

    from biff.models import UserSession

__all__ = ["SessionAddress"]

_NO_SESSION_HINT = (
    "Talk needs a specific session — use talk user:ttyN (run /who to see ttys)."
)
_SELF_TALK = "You can't talk to your own session."


@dataclass(frozen=True, slots=True)
class SessionAddress:
    """The sessions an address is looked up among, seen from *local_repo*.

    *local_repo* settles a ``tty_name`` that several repos share: the local
    one wins, so a name never resolves differently from one call to the next.
    """

    sessions: Sequence[UserSession]
    local_repo: str = ""

    def find(self, user: str, tty: str) -> UserSession | None:
        """Return *user*'s session on *tty*, or ``None`` if there is none.

        Tries the exact hex tty first, then the friendly ``tty_name``; when
        several sessions share that name across repos, prefers the local one.
        """
        session = next(
            (s for s in self.sessions if s.user == user and s.tty == tty), None
        )
        if session is not None:
            return session
        candidates = [s for s in self.sessions if s.user == user and s.tty_name == tty]
        if not candidates:
            return None
        local = [s for s in candidates if s.repo == self.local_repo]
        return local[0] if self.local_repo and local else candidates[0]

    def talk_target(
        self, user: str, tty: str | None, *, sender_key: str
    ) -> tuple[str, str]:
        """Resolve a talk address to ``(session_key, display)``.

        Talk is session-scoped: the address MUST name a session
        (``user:ttyN``).  A bare ``user`` has no unambiguous target.  Talk routes
        on ``(org, identity)`` (talk.tex ``subjectOf``), never on the peer's
        repository, so no target repo is returned.

        Raises ``ValueError`` when *tty* is missing (no session named) or when
        the resolved key equals *sender_key* (self-talk).
        """
        if not tty:
            raise ValueError(_NO_SESSION_HINT)
        session = self.find(user, tty)
        if session is not None:
            key = build_session_key(session.user, session.tty)
        else:
            key = f"{user}:{tty}"
        if key == sender_key:
            raise ValueError(_SELF_TALK)
        return key, f"{user}:{tty}"
