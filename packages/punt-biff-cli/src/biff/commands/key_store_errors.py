"""The errors a key store raises, named apart from the store."""

from __future__ import annotations

__all__ = [
    "KeyExistsError",
    "KeyNotFoundError",
    "OwnerKeyDeniedError",
    "OwnerKeyMismatchError",
]


class OwnerKeyDeniedError(PermissionError):
    """An agent process asked to create or use the owner key."""


class KeyNotFoundError(LookupError):
    """No key is stored under the name asked for."""


class KeyExistsError(ValueError):
    """A key already exists under the name a caller tried to create."""


class OwnerKeyMismatchError(Exception):
    """The released owner secret is not the key recorded when the owner started."""
