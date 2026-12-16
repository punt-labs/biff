"""Where a ``write`` is delivered: the target, and the repos it may reach."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Collection

    from biff.daemon.domain.presence import Presence
    from biff.daemon.operations._messaging import Delivery

__all__ = ["RepoScope", "WriteTarget"]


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
class RepoScope:
    """*local_repo* and the *visible_repos* a write may be delivered to."""

    local_repo: str
    visible_repos: Collection[str]

    def is_visible(self, repo: str) -> bool:
        """Return whether *repo* is the local repo or one of the visible repos."""
        return bool(repo) and (repo == self.local_repo or repo in self.visible_repos)

    def remote(self, repo: str) -> str | None:
        """Return *repo* when delivery must cross repos, else ``None``."""
        if repo and repo != self.local_repo and repo in self.visible_repos:
            return repo
        return None

    def present(self, presence: Presence, user: str) -> str:
        """Pick the repo whose mailbox *user* will drain; raise if they are nowhere."""
        if not presence:
            msg = f"user {user} not found in visible repos"
            raise ValueError(msg)
        return presence.mailbox_repo(self.local_repo)
