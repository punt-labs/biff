"""The vault errors a command can name without importing a vault."""

from __future__ import annotations

import pytest

from biff.commands.key_errors import CorruptKeyError, VaultError


def test_a_corrupt_key_is_a_vault_error() -> None:
    with pytest.raises(VaultError):
        raise CorruptKeyError


def test_a_vault_error_is_not_a_corrupt_key() -> None:
    assert not issubclass(VaultError, CorruptKeyError)
