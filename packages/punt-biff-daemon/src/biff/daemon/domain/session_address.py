"""Find the session a ``user:tty`` address names among a list of sessions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.wire.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Sequence

    from biff.wire.models import UserSession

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

        Tries the exact hex tty first, then the friendly ``tty_name``.
        """
        return self._by_tty(user, tty) or self._by_name(user, tty)

    def talk_target(
        self, user: str, tty: str | None, *, sender_key: str
    ) -> tuple[str, str]:
        """Resolve a talk address to ``(session_key, display)``.

        Talk is session-scoped: the address MUST name a session
        (``user:ttyN``).  A bare ``user`` has no unambiguous target.  Talk routes
        on the identity alone (talk.tex ``subjectOf k = k``), never on the
        peer's repository or organization, so no target repo is returned.

        Raises ``ValueError`` when *tty* is missing (no session named) or when
        the resolved key equals *sender_key* (self-talk).
        """
        if not tty:
            raise ValueError(_NO_SESSION_HINT)
        key = self._key(user, tty)
        if key == sender_key:
            raise ValueError(_SELF_TALK)
        return key, f"{user}:{tty}"

    def _key(self, user: str, tty: str) -> str:
        """Return the key of the session found, else the address as given."""
        session = self.find(user, tty)
        if session is None:
            return f"{user}:{tty}"
        return build_session_key(session.user, session.tty)

    def _by_tty(self, user: str, tty: str) -> UserSession | None:
        return next((s for s in self.sessions if s.user == user and s.tty == tty), None)

    def _by_name(self, user: str, name: str) -> UserSession | None:
        """Return the session of *user* named *name*, the local repo's on a tie."""
        named = [s for s in self.sessions if s.user == user and s.tty_name == name]
        return self._local_first(named)[0] if named else None

    def _local_first(self, sessions: list[UserSession]) -> list[UserSession]:
        """Put the sessions of the local repo before the rest, keeping their order."""
        if not self.local_repo:
            return sessions
        return sorted(sessions, key=lambda s: s.repo != self.local_repo)
