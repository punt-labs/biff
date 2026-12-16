"""Mail of a local relay: per-session and per-user inbox files."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.domain.mailbox_line import parse_mailbox_line
from biff.daemon.stores.local_files import LocalFiles
from biff.wire.atomic_file import AtomicFile
from biff.wire.models import UnreadSummary

if TYPE_CHECKING:
    import uuid
    from collections.abc import Sequence
    from pathlib import Path

    from biff.wire.models import Message

__all__ = ["LocalMail"]


class LocalMail(LocalFiles):
    """Deliver, read and mark the inbox files of a local relay.

    A mixin of the relay.  Broadcast messages go to ``userinbox-{user}.jsonl``
    and targeted ones to ``inbox-{user}-{tty}.jsonl``.  Every change is a
    rewrite by rename, under the directory lock.
    """

    __slots__ = ()

    consumes_on_fetch = False  # mail stays in its inbox file until mark_read

    async def deliver(
        self,
        message: Message,
        *,
        sender_key: str = "",
        target_repo: str | None = None,
    ) -> None:
        """Deliver a message to the recipient's inbox.

        If ``to_user`` contains a ``:`` (targeted), deliver to the
        TTY inbox.  Otherwise (broadcast), deliver to the user's
        broadcast mailbox — no session lookup, persists offline.
        """
        del sender_key, target_repo  # the interface's; one directory has neither
        self._validate_user(message.from_user)
        to = message.to_user  # user:tty is a session's mailbox, a bare user's
        self._validate_user(to.split(":")[0])  # is the broadcast one
        path = (self._inbox_path_for_key if ":" in to else self._user_inbox_path)(to)
        with self._lock():
            if any(m.id == message.id for m in self._read_inbox_file(path)):
                return  # same id twice is one message, as JetStream dedups it
            # Rewritten by rename, like every other change to a mailbox, so a
            # watch on the directory sees an arrival at once (an append to an
            # existing file would not change the directory).  The old text is
            # carried through as it is, so a line this version cannot parse is
            # never dropped by a delivery.
            lines = [*self._lines(path), message.model_dump_json()]
            AtomicFile(path).write("\n".join(lines) + "\n")
            path.chmod(0o600)

    async def fetch(self, session_key: str) -> list[Message]:
        """Get unread messages for a session, oldest first."""
        return [m for m in self._read_inbox(session_key) if not m.read]

    async def mark_read(self, session_key: str, ids: Sequence[uuid.UUID]) -> None:
        """Mark messages as read.  Rewrites the session's inbox atomically."""
        self._mark_read(self._inbox_path_for_key(session_key), ids)

    async def get_unread_summary(self, session_key: str) -> UnreadSummary:
        """Count unread messages across TTY and user inboxes."""
        user = session_key.split(":")[0]
        unread = [*await self.fetch(session_key), *await self.fetch_user_inbox(user)]
        return UnreadSummary(count=len(unread))

    async def inbox_high_water(self, session_key: str) -> int:
        """Count the message lines ever delivered to the session's two inboxes.

        A read marks a line in place and never removes one, so the number only
        rises, by exactly one for each arrival.
        """
        if not self._data_dir.is_dir():
            return 0  # no mail has ever been delivered here
        user = session_key.split(":")[0]
        paths = (self._inbox_path_for_key(session_key), self._user_inbox_path(user))
        return sum(len(self._lines(path)) for path in paths)

    # -- Messages (user inbox) --

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        """Get unread messages from the user's broadcast mailbox."""
        path = self._user_inbox_path(user)
        return [m for m in self._read_inbox_file(path) if not m.read]

    async def mark_read_user_inbox(self, user: str, ids: Sequence[uuid.UUID]) -> None:
        """Mark messages as read in the user's broadcast mailbox."""
        self._mark_read(self._user_inbox_path(user), ids)

    @staticmethod
    def _marked(line: str, ids: set[uuid.UUID]) -> str:
        """Return *line* with its message marked read if it is one of *ids*."""
        msg = parse_mailbox_line(line)
        if msg and msg.id in ids:
            return msg.model_copy(update={"read": True}).model_dump_json()
        return line

    def _mark_read(self, path: Path, ids: Sequence[uuid.UUID]) -> None:
        """Mark the messages *ids* read in the inbox at *path*.

        Works on raw lines and changes only the parsed lines being marked, so a
        line this version cannot parse (from a newer biff) is kept as it is.
        """
        with self._lock():
            lines = self._lines(path)
            wanted = set(ids)
            marked = [self._marked(line, wanted) for line in lines]
            if marked != lines:
                AtomicFile(path).write("\n".join(marked) + "\n")
                path.chmod(0o600)

    def _read_inbox(self, session_key: str) -> list[Message]:
        """Read all messages from a session's TTY inbox."""
        return self._read_inbox_file(self._inbox_path_for_key(session_key))
