"""The key store errors a command can name without importing the store."""

from __future__ import annotations

from biff.commands.key_store_errors import (
    KeyExistsError,
    KeyNotFoundError,
    OwnerKeyDeniedError,
    OwnerKeyMismatchError,
)


def test_the_store_errors_keep_their_builtin_parents() -> None:
    assert issubclass(OwnerKeyDeniedError, PermissionError)
    assert issubclass(KeyNotFoundError, LookupError)
    assert issubclass(KeyExistsError, ValueError)
    assert issubclass(OwnerKeyMismatchError, Exception)
