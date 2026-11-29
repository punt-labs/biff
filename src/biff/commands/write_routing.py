"""Resolve where a ``write`` is delivered: a session, or a user's mailbox."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from biff._stdlib import display_repo_name
from biff.commands.session_address import SessionAddress
from biff.presence_liveness import live_sessions
from biff.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from biff.commands._messaging import Delivery
    from biff.models import UserSession
    from biff.relay import Relay

__all__ = ["Presence", "WriteRouter", "WriteTarget"]


@dataclass(frozen=True, slots=True)
class WriteTarget:
    """Where a ``write`` is delivered.

    *forwarded* is true when the addressed tty has no holder and the
    message goes to the user's mailbox instead.
    """

    relay_key: str
    display: str
    target_repo: str | None
    forwarded: bool = False
    notice: str = ""

    def report(self, delivery: Delivery) -> str:
        """Return the text to show the sender for a finished delivery.

        A successful forward says so (with the part count, like a plain
        send); a failed delivery keeps its own text.
        """
        if self.forwarded and delivery.ok:
            suffix = f" ({delivery.parts} parts)" if delivery.parts > 1 else ""
            return f"{self.notice}{suffix}"
        return delivery.text


@dataclass(frozen=True, slots=True)
class Presence:
    """One user's sessions across the visible repos."""

    _sessions: tuple[UserSession, ...]

    @classmethod
    def of(cls, sessions: Sequence[UserSession], user: str) -> Self:
        """Return *user*'s presence among *sessions*."""
        return cls(tuple(s for s in sessions if s.user == user))

    def __bool__(self) -> bool:
        """Return whether the user has a session in any visible repo."""
        return bool(self._sessions)

    def mailbox_repo(self, local_repo: str) -> str:
        """Pick the repo whose mailbox the user will drain next, or ``""``.

        The mailbox is repo-scoped and a recipient drains only the repo
        where they run, so prefer repos with a live session; with none
        live, any repo they are present in (a dormant session revives and
        drains it).  *local_repo* wins among the candidates; otherwise the
        one with the latest real tool call (``last_tool_at``, not the
        heartbeat), so mail goes where they last worked.  Ties go to the
        first repo by name.  ``""`` means the user is present nowhere.
        """
        live = live_sessions(self._sessions) or self._sessions
        candidates = sorted(live, key=lambda s: s.repo)
        if any(s.repo == local_repo for s in candidates):
            return local_repo
        latest = max(candidates, key=lambda s: s.last_tool_at, default=None)
        return latest.repo if latest else ""


@dataclass(frozen=True, slots=True)
class WriteRouter:
    """Routes a write address, sent from *local_repo*, to its delivery target."""

    local_repo: str
    visible_repos: Collection[str]

    async def find(self, relay: Relay, user: str, tty: str | None) -> WriteTarget:
        """Fetch what :meth:`resolve` needs from *relay*, then resolve.

        Every write needs the visible sessions: a bare ``user`` goes to the
        mailbox of the repo where that user reads.
        A named session that has ended leaves no session row, so its repo
        comes from session history: the message then reaches the mailbox
        the sender addressed instead of whichever repo the user is in.
        """
        if not user:
            msg = "Empty user: give a user or user:tty to write to."
            raise ValueError(msg)
        sessions = await relay.get_sessions_for_repos(frozenset(self.visible_repos))
        if not tty:
            return self.resolve(sessions, user, None)
        if self._address(sessions).find(user, tty):
            return self.resolve(sessions, user, tty)
        addressed_repo = await relay.last_session_repo(f"{user}:{tty}") or ""
        return self.resolve(sessions, user, tty, addressed_repo=addressed_repo)

    def resolve(
        self,
        sessions: Sequence[UserSession],
        user: str,
        tty: str | None,
        addressed_repo: str = "",
    ) -> WriteTarget:
        """Resolve a write address to its delivery target.

        A bare ``user`` targets the user's mailbox in the repo where they
        read (:meth:`Presence.mailbox_repo`), or the local mailbox when they
        are present in no visible repo.  ``user:tty`` targets
        the session holding that tty; when nobody holds it, the message is
        forwarded to the user's mailbox in *addressed_repo* — the visible
        repo where the named session last ran — or, without one, in a repo
        where the user is present.  Raises ``ValueError`` when neither
        identifies the user, so a message never reaches a user the sender
        did not name.
        """
        presence = Presence.of(sessions, user)
        if not tty:
            remote = self._remote(presence.mailbox_repo(self.local_repo))
            return WriteTarget(relay_key=user, display=user, target_repo=remote)
        session = self._address(sessions).find(user, tty)
        if session is not None:
            return WriteTarget(
                relay_key=build_session_key(session.user, session.tty),
                display=f"{user}:{tty}",
                target_repo=self._remote(session.repo),
            )
        if not self._is_visible(addressed_repo):
            addressed_repo = self._present_repo(presence, user)
        where = f" in {display_repo_name(addressed_repo)}" if addressed_repo else ""
        return WriteTarget(
            relay_key=user,
            display=user,
            target_repo=self._remote(addressed_repo),
            forwarded=True,
            notice=(
                f"{tty} has no active session; delivered to {user}'s mailbox"
                f"{where} (their next session there will see it)."
            ),
        )

    def _address(self, sessions: Sequence[UserSession]) -> SessionAddress:
        return SessionAddress(sessions, self.local_repo)

    def _is_visible(self, repo: str) -> bool:
        return bool(repo) and (repo == self.local_repo or repo in self.visible_repos)

    def _remote(self, repo: str) -> str | None:
        """Return *repo* when delivery must cross repos, else ``None``."""
        if repo and repo != self.local_repo and repo in self.visible_repos:
            return repo
        return None

    def _present_repo(self, presence: Presence, user: str) -> str:
        """Pick the repo whose mailbox *user* will drain, absent a named one."""
        if not presence:
            msg = f"user {user} not found in visible repos"
            raise ValueError(msg)
        return presence.mailbox_repo(self.local_repo)
