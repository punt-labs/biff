"""Reading a NATS relay's inboxes: fetch, unread counts and the arrival mark."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from nats.js.errors import NotFoundError

from biff.daemon.stores.nats_inbox_fetch import InboxFetch
from biff.daemon.stores.nats_missing import StoreMissingError
from biff.wire.models import UnreadSummary

if TYPE_CHECKING:
    from collections.abc import Sequence
    from uuid import UUID

    from biff.wire.models import Message

__all__ = ["NatsInbox"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")


class NatsInbox(InboxFetch):
    """The mail a NATS relay holds for a session and for a user.

    A mixin of the relay.  A fetch consumes: it acks every frame and the work
    queue deletes it, so :meth:`mark_read` has nothing to do.  Counts read the
    stream's subject statistics and create no consumer.
    """

    __slots__ = ()

    consumes_on_fetch = True  # fetch acks every frame and the work queue deletes it

    async def fetch(self, session_key: str) -> list[Message]:
        """Pull and ack all messages — WORK_QUEUE deletes them on ack."""
        js, _ = await self._link.ensure_connected()
        return await self._fetch_from_subject(
            js,
            subject=self._subject_for_key(session_key),
            durable=self._durable_name(session_key),
            stream=self._stream_name,
        )

    async def mark_read(self, session_key: str, ids: Sequence[UUID]) -> None:
        """No-op — messages are consumed (deleted) by :meth:`fetch`."""

    # -- Messages (user inbox) --

    async def fetch_user_inbox(self, user: str) -> list[Message]:
        """Pull and ack all messages from the user's broadcast inbox."""
        self._validate_user(user)
        js, _ = await self._link.ensure_connected()
        return await self._fetch_from_subject(
            js,
            subject=self._user_subject(user),
            durable=self._user_durable_name(user),
            stream=self._stream_name,
        )

    async def mark_read_user_inbox(self, user: str, ids: Sequence[UUID]) -> None:
        """Poke the user's other sessions: shared mail was consumed (deleted).

        Nothing else tells them their unread count fell, now that no timer
        recomputes it.  :meth:`fetch_user_inbox` did the consuming.
        """
        del ids  # the interface's; consuming is all the NATS relay needs
        await self._publish_inbox_notification(self._repo_name, user)

    async def get_unread_summary(self, session_key: str) -> UnreadSummary:
        """Count unread messages across TTY and user inboxes.

        Uses ``stream_info()`` with subject filters — zero consumers
        created (DES-015).
        """
        js, _ = await self._link.ensure_connected()
        user = session_key.split(":")[0]
        tty_subject = self._subject_for_key(session_key)
        user_subject = self._user_subject(user)

        tty_count = user_count = 0
        try:
            tty_info = await self._link.tracked(
                "stream_info",
                js.stream_info(self._stream_name, subjects_filter=tty_subject),
            )
            if tty_info.state.subjects:
                tty_count = tty_info.state.subjects.get(tty_subject, 0)
        except NotFoundError as exc:
            self._require_stream(exc)
        # Re-anchor to the current connection: the first tracked call's await
        # may have let a concurrent loop rebuild the link's client, leaving
        # `js` stale.  Fast path returns cached handles, so the owner captured at
        # tracked entry matches the connection this awaitable runs on.
        # Keep this outside the try so a rebuild raising BucketNotFoundError (a
        # NotFoundError subclass) surfaces as a provisioning failure instead of
        # being swallowed into a tty_count-only undercount.
        js, _ = await self._link.ensure_connected()
        try:
            user_info = await self._link.tracked(
                "stream_info",
                js.stream_info(self._stream_name, subjects_filter=user_subject),
            )
            if user_info.state.subjects:
                user_count = user_info.state.subjects.get(user_subject, 0)
        except NotFoundError as exc:
            self._require_stream(exc)
        self._missing.found(self._stream_name)
        return UnreadSummary(count=tty_count + user_count)

    def _require_stream(self, exc: NotFoundError) -> None:
        """Raise when *exc* says the inbox stream is gone; an absent subject is empty.

        An empty inbox is normal, but a purged stream reads the same, so it is
        warned about once and fails the read, which a poll reports as degraded.
        """
        if self._missing.gone(exc, self._stream_name):
            msg = f"stream {self._stream_name} is missing"
            raise StoreMissingError(msg) from exc

    async def inbox_high_water(self, session_key: str) -> int:
        """Return the larger stream sequence of the last message in either inbox.

        A last-message-by-subject lookup creates no consumer (DES-015).  The
        stream is shared by every inbox, so sequences have gaps; only their
        order matters.  A read deletes the message, so the value can fall or
        be 0, but the next arrival takes a sequence above every earlier one.
        """
        seqs = [0]
        for subject in (
            self._subject_for_key(session_key),
            self._user_subject(session_key.split(":")[0]),
        ):
            js, _ = await self._link.ensure_connected()
            try:
                raw = await self._link.tracked(
                    "get_last_msg", js.get_last_msg(self._stream_name, subject)
                )
            except NotFoundError as exc:
                self._require_stream(exc)
                logger.debug("no inbox message on %s in %s", subject, self._repo_name)
                continue
            seqs.append(raw.seq or 0)
        self._missing.found(self._stream_name)
        return max(seqs)
