"""A vault chosen on first use, so a command that needs none opens none."""

from __future__ import annotations

import pytest

from biff.commands.deferred_vault import DeferredVault, deferred_vaults
from biff.commands.key_vault import SecretVault, VaultKey

_KEY = VaultKey("biff", "owner")


class _Vault:
    """A vault that keeps secrets in memory under a label."""

    def __init__(self, label: str) -> None:
        self._label = label
        self._secrets: dict[VaultKey, str] = {}

    @property
    def label(self) -> str:
        return self._label

    def get(self, key: VaultKey) -> str | None:
        return self._secrets.get(key)

    def has(self, key: VaultKey) -> bool:
        return key in self._secrets

    def put(self, key: VaultKey, secret: str) -> None:
        self._secrets[key] = secret


def test_the_real_vault_is_not_chosen_until_first_use() -> None:
    chosen: list[str] = []

    def resolve() -> SecretVault:
        chosen.append("vault")
        return _Vault("memory")

    DeferredVault(resolve)
    assert chosen == []


def test_the_real_vault_is_chosen_once_for_every_call() -> None:
    chosen: list[str] = []

    def resolve() -> SecretVault:
        chosen.append("vault")
        return _Vault("memory")

    vault = DeferredVault(resolve)
    vault.put(_KEY, "s3cret")
    assert (vault.get(_KEY), vault.has(_KEY), vault.label) == ("s3cret", True, "memory")
    assert chosen == ["vault"]


def test_a_failed_choice_is_tried_again_at_the_next_use() -> None:
    attempts: list[int] = []

    def resolve() -> SecretVault:
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("vault unreachable")
        return _Vault("memory")

    vault = DeferredVault(resolve)
    with pytest.raises(OSError, match="vault unreachable"):
        vault.has(_KEY)
    assert not vault.has(_KEY)
    assert len(attempts) == 2


def test_the_owner_and_agent_vaults_come_from_one_choice() -> None:
    chosen: list[str] = []
    owner, agent = _Vault("owner"), _Vault("agent")

    def resolve() -> tuple[SecretVault, SecretVault]:
        chosen.append("pair")
        return owner, agent

    owner_vault, agent_vault = deferred_vaults(resolve)
    assert (owner_vault.label, agent_vault.label) == ("owner", "agent")
    assert chosen == ["pair"]
