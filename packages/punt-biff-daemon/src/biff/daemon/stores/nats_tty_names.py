"""Tty name reservations and reclaim hints in the names bucket of a NATS relay."""

from __future__ import annotations

import logging
from contextlib import suppress

from nats.js.errors import (
    BucketNotFoundError,
    KeyNotFoundError,
    KeyWrongLastSequenceError,
    NotFoundError,
)

from biff.daemon.stores.nats_session_rows import SessionRows
from biff.wire.tty import (
    SID_HINT_NAMESPACE,
    validate_reclaimable_name,
    validate_routing_id,
)

__all__ = ["NatsTtyNames"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")


class NatsTtyNames(SessionRows):
    """The names a NATS relay reserves for sessions, and the hints to reclaim them.

    A mixin of the relay.  Reservations live in the shared names bucket as
    ``{user}.{name}``; a reclaim hint is ``{user}.sid.{session_id}`` in the same
    bucket, which a clean exit leaves behind.
    """

    __slots__ = ()

    async def reserve_tty_name(self, user: str, name: str, session_key: str) -> bool:
        """Atomically reserve a TTY name via NATS KV ``create()``.

        Returns ``True`` on success, ``False`` if the name is already taken.
        """
        self._validate_user(user)
        names_kv = await self._link.ensure_names_kv()
        key = f"{user}.{name}"
        try:
            await names_kv.create(key, session_key.encode())
            return True
        except KeyWrongLastSequenceError:
            return False

    async def release_tty_name(self, user: str, name: str) -> None:
        """Release a TTY name reservation."""
        self._validate_user(user)
        names_kv = await self._link.ensure_names_kv()
        key = f"{user}.{name}"
        with suppress(KeyNotFoundError, BucketNotFoundError):
            await names_kv.delete(key)

    async def release_tty_name_if(self, user: str, name: str, owner: str) -> bool:
        """Delete *name*'s reservation only if *owner* still holds it.

        ``kv.delete`` names the revision that was read and fails if the entry has
        moved, so a name that changed hands after the check is never freed.
        """
        self._validate_user(user)
        names = await self._link.ensure_names_kv()
        key = f"{user}.{name}"
        try:
            entry = await names.get(key)
        except (KeyNotFoundError, BucketNotFoundError):
            return False
        if not entry.value or entry.value.decode() != owner:
            return False
        return await self._delete_at(names, key, entry.revision)

    async def refresh_tty_reservation(
        self, user: str, name: str, session_key: str
    ) -> None:
        """Refresh a TTY name reservation to prevent TTL expiry.

        Uses compare-and-set to avoid overwriting a reservation
        legitimately claimed by another session after TTL lapse.
        """
        # INFO throughout: refresh runs inside the background heartbeat loop,
        # and every branch here is a benign, self-recovering reservation race
        # (TTL lapse, another session took the name, concurrent update).  At
        # WARNING these would clear the CLI's stderr floor and print into the
        # interactive REPL; at INFO biff.log keeps the detail.
        self._validate_user(user)
        names_kv = await self._link.ensure_names_kv()
        key = f"{user}.{name}"
        try:
            entry = await names_kv.get(key)
        except (KeyNotFoundError, BucketNotFoundError):
            logger.info("TTY reservation gone, cannot refresh")
            return
        if entry.value is None or entry.value.decode() != session_key:
            logger.info("TTY reservation owned by another session, skipping refresh")
            return
        try:
            await names_kv.update(key, session_key.encode(), last=entry.revision)
        except KeyWrongLastSequenceError:
            logger.info("TTY reservation changed concurrently, skipping refresh")

    async def get_tty_reservation_owner(self, user: str, name: str) -> str | None:
        """Return the session key that holds *name*, or ``None``."""
        self._validate_user(user)
        names_kv = await self._link.ensure_names_kv()
        key = f"{user}.{name}"
        try:
            entry = await names_kv.get(key)
            return entry.value.decode() if entry.value else None
        except (KeyNotFoundError, BucketNotFoundError):
            return None

    async def list_reserved_names(self, user: str) -> list[str]:
        """List reserved TTY names for a user via stream_info subject filter.

        Parses the tty_name from the KV subject
        ``$KV.{names_bucket}.{user}.{tty_name}``.
        """
        self._validate_user(user)
        js, _ = await self._link.ensure_connected()
        kv_prefix = f"$KV.{self._names_bucket}."
        user_filter = f"{kv_prefix}{user}.>"
        try:
            info = await js.stream_info(f"KV_{self._names_bucket}", user_filter)
        except NotFoundError:
            return []
        if not info.state.subjects:
            return []
        names: list[str] = []
        for subject in info.state.subjects:
            key = subject.removeprefix(kv_prefix)
            parts = key.split(".", maxsplit=1)
            if len(parts) == 2 and parts[0] == user:
                name = parts[1]
                # Skip the session_id->tty reclaim namespace:
                # {user}.sid.{session_id} is a hint, not a reserved tty name.
                if name.startswith(f"{SID_HINT_NAMESPACE}."):
                    continue
                names.append(name)
        return names

    def _sid_hint_key(self, user: str, session_id: str) -> str:
        """Names-KV key for a session_id reclaim hint: ``{user}.sid.{sid}``.

        Validate both segments before building the subject key — the
        session_id is a routing token that becomes a NATS subject segment,
        so a dotted/special value could inject extra segments.
        """
        self._validate_user(user)
        error = validate_routing_id(session_id)
        if error is not None:
            raise ValueError(error)
        return f"{user}.{SID_HINT_NAMESPACE}.{session_id}"

    async def get_session_tty_hint(self, user: str, session_id: str) -> str | None:
        """Return the last tty_name this session_id claimed, or ``None``.

        Survives clean-exit reservation release (the tty reservation is
        gone, this hint is not), so a resumed session reclaims its prior
        ``ttyN``.  Shares the names bucket's 3-day TTL.
        """
        names_kv = await self._link.ensure_names_kv()
        try:
            entry = await names_kv.get(self._sid_hint_key(user, session_id))
            return entry.value.decode() if entry.value else None
        except (KeyNotFoundError, BucketNotFoundError):
            return None

    async def set_session_tty_hint(self, user: str, session_id: str, name: str) -> None:
        """Record the tty_name this session_id claimed (upsert).

        Validate the name before writing (defense in depth): the value is
        read back as a reclaim candidate and reserved as a KV key, so a
        malformed or namespace-colliding name must never be persisted.
        """
        error = validate_reclaimable_name(name)
        if error is not None:
            raise ValueError(error)
        kv = await self._link.ensure_names_kv()
        await kv.put(self._sid_hint_key(user, session_id), name.encode())
