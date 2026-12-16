"""The errors a vault raises, named apart from any vault."""

from __future__ import annotations

__all__ = ["CorruptKeyError", "VaultError"]


class VaultError(Exception):
    """A vault could not store or release a secret."""


class CorruptKeyError(VaultError):
    """A vault released a value that is not a key: damaged or tampered with."""
