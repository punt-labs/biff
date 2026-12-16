"""Where a command learns which roles a handle holds."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, Self, final

from biff.wire.role_entry import RoleEntry

__all__ = ["RoleSource", "RoleTable"]


class RoleSource(Protocol):
    """Answers which roles a handle holds in the teams of one repository."""

    def roles_of(self, handle: str) -> tuple[RoleEntry, ...]:
        """Return every role *handle* holds, empty when it holds none."""
        ...


@final
class RoleTable:
    """Roles held in memory by handle, for a session with no team files to read."""

    __slots__ = ("_roles",)

    _roles: Mapping[str, tuple[RoleEntry, ...]]

    def __new__(cls, roles: Mapping[str, tuple[RoleEntry, ...]]) -> Self:
        """Hold *roles*, keyed by the handle that holds them."""
        self = super().__new__(cls)
        self._roles = roles
        return self

    @classmethod
    def empty(cls) -> Self:
        """Return a table in which no handle holds a role."""
        return cls({})

    def roles_of(self, handle: str) -> tuple[RoleEntry, ...]:
        """Return the roles *handle* holds, empty when it is not in the table."""
        return self._roles.get(handle, ())
