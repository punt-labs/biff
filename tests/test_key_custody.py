"""The key store answers the custody port a command is written against."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands.key_store import CallerKind, KeyStore
from biff.commands.owner_records import OwnerRecords
from tests._memory_vault import MemoryVault

if TYPE_CHECKING:
    from pathlib import Path

    from biff.commands.key_custody import KeyCustody


def test_the_key_store_is_a_key_custody(tmp_path: Path) -> None:
    custody: KeyCustody = KeyStore(
        MemoryVault(),
        MemoryVault(),
        CallerKind.HUMAN,
        OwnerRecords(tmp_path / "records"),
    )
    assert custody.agent_pubkey("claude") == custody.existing_agent_pubkey("claude")
