"""Session history and the team wall of a NATS relay."""

from __future__ import annotations

import logging
from contextlib import suppress

from nats.js.errors import BucketNotFoundError, KeyNotFoundError
from pydantic import ValidationError

from biff.daemon.stores.nats_linked import NatsLinked
from biff.daemon.stores.nats_session_rows import SessionRows
from biff.daemon.stores.wtmp_reader import WtmpReader
from biff.wire.models import SessionEvent, WallPost

__all__ = ["NatsHistory", "NatsWall"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")


class NatsHistory(NatsLinked):
    """The log of sessions that began and ended, kept in the wtmp stream.

    A mixin of the relay.  The stream is optional: when it could not be
    provisioned every method here does nothing and reads as empty.
    """

    __slots__ = ()

    _wtmp_prefix: str

    def _wtmp_subject(self, user: str) -> str:
        """NATS subject for a user's wtmp events: ``biff.{repo}.wtmp.{user}``."""
        self._validate_user(user)
        return f"{self._wtmp_prefix}.{user}"

    async def append_wtmp(self, event: SessionEvent) -> None:
        """Publish a session event to the wtmp stream."""
        js, _ = await self._link.ensure_connected()
        if not self._link.wtmp_available:
            return
        subject = self._wtmp_subject(event.user)
        await self._link.tracked(
            "publish", js.publish(subject, event.model_dump_json().encode())
        )

    async def get_wtmp(
        self, *, user: str | None = None, count: int = 25
    ) -> list[SessionEvent]:
        """Fetch recent session events from the wtmp stream.

        Returns up to *count* events, most recent first.  When *user*
        is given, only events for that user are returned (filtered
        by NATS subject).
        """
        js, _ = await self._link.ensure_connected()
        if not self._link.wtmp_available:
            return []
        subject = self._wtmp_subject(user) if user else f"{self._wtmp_prefix}.>"
        reader = WtmpReader(js, self._wtmp_stream, f"{self._repo_name}-wtmp-peek")
        return await reader.recent(subject, max(1, min(count, 1000)))

    async def last_session_repo(self, address: str) -> str | None:
        """Return the repo of the latest event for session ``user:tty``.

        Reads the user's wtmp across every repo (the stream keeps 30
        days), so a write to an ended session can forward to the mailbox
        of the repo that session ran in.
        """
        js, _ = await self._link.ensure_connected()
        if not self._link.wtmp_available:
            return None
        user, tty = address.split(":", maxsplit=1)
        self._validate_user(user)
        reader = WtmpReader(js, self._wtmp_stream, f"{self._repo_name}-wtmp-scan")
        return await reader.last_repo(f"{self._stream_prefix}.*.wtmp.{user}", tty)


class NatsWall(SessionRows):
    """The team wall, one post per repo in the sessions bucket.

    A mixin of the relay.  Every write is followed by a best-effort wake poke so
    peers reconcile their display without waiting for a scheduled pass.
    """

    __slots__ = ()

    async def set_wall(self, wall: WallPost | None) -> None:
        """Set or clear the team wall in the sessions KV bucket.

        After the authoritative KV write, publishes a best-effort
        wall-change wake poke so peers in this repo reconcile
        their display queue on their next woken tick instead of waiting
        for a scheduled poll.
        """
        _, kv = await self._link.ensure_connected()
        if wall is None:
            with suppress(KeyNotFoundError, BucketNotFoundError):
                await kv.delete(self._wall_kv_key)
        else:
            await self._link.tracked(
                "kv.put", kv.put(self._wall_kv_key, wall.model_dump_json().encode())
            )
        await self._publish_wall_notification(self._repo_name)

    async def get_wall(self, *, repo: str | None = None) -> WallPost | None:
        """Read the active wall, returning ``None`` if absent or expired.

        When *repo* is given, reads that repo's wall instead of this
        instance's own wall (cross-repo wall check, DES-030).
        """
        _, kv = await self._link.ensure_connected()
        key = self.wall_kv_key(repo) if repo else self._wall_kv_key
        try:
            entry = await self._link.tracked("kv.get", kv.get(key))
            if entry.value is None:
                return None
            wall = WallPost.model_validate_json(entry.value)
        except BucketNotFoundError as exc:
            self._missing.gone(exc, self._kv_bucket)
            return None
        except (KeyNotFoundError, ValidationError, ValueError):
            return None
        if wall.is_expired:
            # Re-resolve the handle immediately before use (the same
            # freshness discipline tracked callers follow): the
            # ``kv.get`` above is a genuine ``await``, during which a
            # concurrent wedge teardown could have discarded the client the
            # outer ``kv`` is bound to, stranding this delete on a closed
            # connection instead of rebuilding.
            _, kv = await self._link.ensure_connected()
            # Delete at the revision read: a wall posted since then is not
            # ours to remove, so read again and return that one.
            if await self._delete_at(kv, key, entry.revision):
                return None
            return await self.get_wall(repo=repo)
        return wall

    async def set_wall_for_repo(self, repo: str, wall: WallPost | None) -> None:
        """Set or clear a wall for a specific repo (cross-repo broadcast).

        After the authoritative KV write, publishes a best-effort
        wall-change wake poke to *repo* so its peers reconcile
        promptly rather than at their next ``ArrivalPoll`` interval pass.

        *repo* is validated before it reaches either the KV key or the
        poke subject: a repo carrying a ``.`` would otherwise expand the
        ``{repo}.wall`` key into extra tokens (and the poke path validates
        anyway, so an unvalidated key write beside a validated poke would
        diverge).
        """
        self._validate_repo(repo)
        _, kv = await self._link.ensure_connected()
        key = self.wall_kv_key(repo)
        if wall is None:
            with suppress(KeyNotFoundError, BucketNotFoundError):
                await kv.delete(key)
        else:
            await kv.put(key, wall.model_dump_json().encode())
        await self._publish_wall_notification(repo)

    async def _publish_wall_notification(self, repo: str) -> None:
        """Publish a payload-less wake poke for a wall change in *repo*.

        Mirrors :meth:`_publish_inbox_notification`'s error discipline:
        resolves the client via :meth:`NatsLink.live_nc_or_reconnect` and never
        propagates a failure, since the KV write in :meth:`set_wall` /
        :meth:`set_wall_for_repo` — the authoritative path — has already
        succeeded by the time this runs.  The poke carries no payload; the
        subscriber (the daemon's ``PushFeed``, which listens on
        :meth:`wall_notify_subject`) only wakes the push loop, whose next
        pass recomputes ``get_wall()``.  Without it a peer waits for its own
        scheduled pass, which a wedged connection can delay for minutes.
        """
        try:
            nc = await self._link.live_nc_or_reconnect()
            await nc.publish(self.wall_notify_subject(repo), b"1")
        except Exception:
            logger.debug("Wall notification failed for %s", repo, exc_info=True)
