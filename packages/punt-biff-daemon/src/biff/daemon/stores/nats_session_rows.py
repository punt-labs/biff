"""Compare-and-set edits of presence rows and tty name reservations in NATS."""

from __future__ import annotations

from typing import TYPE_CHECKING

from nats.js.errors import (
    BadRequestError,
    BucketNotFoundError,
    KeyNotFoundError,
    KeyWrongLastSequenceError,
)

from biff.daemon.domain.session_edit import SessionChangedError
from biff.wire.models import UserSession

if TYPE_CHECKING:
    from collections.abc import Awaitable

    from nats.js import JetStreamContext
    from nats.js.kv import KeyValue

    from biff.daemon.domain.session_edit import SessionEdit

__all__ = ["SessionRows"]

_WRONG_LAST_SEQUENCE = 10071  # the JetStream error code for a stale revision
_TRIES = 3  # a later heartbeat tick retries what these do not land


class SessionRows:
    """The compare-and-set a NATS relay applies to a session row.

    A mixin of the relay: it needs the relay's connection, its request
    accounting, its row key and its names bucket, declared below and supplied
    by the relay.
    """

    __slots__ = ()

    def _kv_key(self, session_key: str) -> str:
        raise NotImplementedError

    async def _ensure_connected(self) -> tuple[JetStreamContext, KeyValue]:
        raise NotImplementedError

    async def _ensure_names_kv(self) -> KeyValue:
        raise NotImplementedError

    @staticmethod
    def _validate_user(user: str) -> str:
        raise NotImplementedError

    async def _tracked[T](self, operation: str, awaitable: Awaitable[T]) -> T:
        raise NotImplementedError

    async def update_session_if(self, edit: SessionEdit) -> UserSession | None:
        """Store ``edit.change(row)`` if no one wrote the row since it was read.

        ``kv.update`` names the revision that was read and fails if the row has
        moved; the read, the change and the write are then tried again, at most
        three times, so a plan saved in between is seen by the change and never
        overwritten.  ``None`` means the row is absent.

        Raises:
            SessionChangedError: Other writers won every try.
        """
        kv_key = self._kv_key(edit.key)
        for _ in range(_TRIES):
            _, kv = await self._ensure_connected()
            try:
                entry = await self._tracked("kv.get", kv.get(kv_key))
            except (KeyNotFoundError, BucketNotFoundError):
                return None
            if entry.value is None:
                return None
            existing = UserSession.model_validate_json(entry.value)
            updated = edit.change(existing)
            if updated is existing:
                return existing
            _, kv = await self._ensure_connected()  # re-anchor after the get
            try:
                await self._tracked(
                    "kv.update",
                    kv.update(
                        kv_key, updated.model_dump_json().encode(), last=entry.revision
                    ),
                )
            except KeyWrongLastSequenceError:
                continue
            return updated
        msg = f"session {edit.key} changed concurrently; gave up after {_TRIES} tries"
        raise SessionChangedError(msg)

    async def release_tty_name_if(self, user: str, name: str, owner: str) -> bool:
        """Delete *name*'s reservation only if *owner* still holds it.

        ``kv.delete`` names the revision that was read and fails if the entry has
        moved, so a name that changed hands after the check is never freed.
        """
        self._validate_user(user)
        names = await self._ensure_names_kv()
        key = f"{user}.{name}"
        try:
            entry = await names.get(key)
        except (KeyNotFoundError, BucketNotFoundError):
            return False
        if not entry.value or entry.value.decode() != owner:
            return False
        return await self._delete_at(names, key, entry.revision)

    @staticmethod
    async def _delete_at(kv: KeyValue, key: str, revision: int | None) -> bool:
        """Delete *key* only if it is still at *revision*; say whether it was.

        ``KeyValue.delete`` does not translate a stale revision as ``update``
        does: the server's wrong-last-sequence answer arrives as a
        ``BadRequestError``.  A key that is already gone counts as not deleted.
        *revision* is optional only in nats-py's types; an entry just read has one.
        """
        try:
            await kv.delete(key, last=revision)
        except (KeyNotFoundError, BucketNotFoundError, KeyWrongLastSequenceError):
            return False
        except BadRequestError as exc:
            if exc.err_code != _WRONG_LAST_SEQUENCE:
                raise
            return False
        return True
