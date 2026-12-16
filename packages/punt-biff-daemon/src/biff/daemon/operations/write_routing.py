"""Resolve where a ``write`` is delivered: a session, or a user's mailbox."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.daemon.domain.presence import Presence
from biff.daemon.domain.session_address import SessionAddress
from biff.daemon.operations.write_target import RepoScope, WriteTarget
from biff.wire.repo_label import RepoLabel
from biff.wire.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence

    from biff.daemon.domain.relay_port import Relay
    from biff.wire.models import UserSession

__all__ = ["WriteRouter"]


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
        if SessionAddress(sessions, self.local_repo).find(user, tty):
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
        session = SessionAddress(sessions, self.local_repo).find(user, tty)
        if session is not None:
            return WriteTarget(
                relay_key=build_session_key(session.user, session.tty),
                display=f"{user}:{tty}",
                target_repo=self._remote(session.repo),
            )
        if not self._is_visible(addressed_repo):
            addressed_repo = self._present_repo(presence, user)
        where = f" in {RepoLabel(addressed_repo)!s}" if addressed_repo else ""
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

    def _is_visible(self, repo: str) -> bool:
        return RepoScope(self.local_repo, self.visible_repos).is_visible(repo)

    def _remote(self, repo: str) -> str | None:
        return RepoScope(self.local_repo, self.visible_repos).remote(repo)

    def _present_repo(self, presence: Presence, user: str) -> str:
        return RepoScope(self.local_repo, self.visible_repos).present(presence, user)
