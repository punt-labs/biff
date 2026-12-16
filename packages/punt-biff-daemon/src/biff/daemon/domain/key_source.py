"""Where a command learns the published keys of the users it lists."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Protocol, Self, final

from biff.wire.models import UserSession

__all__ = ["KeySource", "KeyTable"]


class KeySource(Protocol):
    """Answers which published key each listed user holds."""

    async def lookup(self, sessions: Iterable[UserSession]) -> dict[str, str]:
        """Return the key of each session user that has one, by user handle."""
        ...


@final
class KeyTable:
    """Keys held in memory by handle, for a session with no key directory to read."""

    __slots__ = ("_keys",)

    _keys: Mapping[str, str]

    def __new__(cls, keys: Mapping[str, str]) -> Self:
        """Hold *keys*, keyed by the handle that owns each."""
        self = super().__new__(cls)
        self._keys = keys
        return self

    @classmethod
    def empty(cls) -> Self:
        """Return a table in which no user has a key."""
        return cls({})

    async def lookup(self, sessions: Iterable[UserSession]) -> dict[str, str]:
        """Return the key of each session user that is in the table."""
        users = dict.fromkeys(s.user for s in sessions)
        return {user: self._keys[user] for user in users if user in self._keys}
