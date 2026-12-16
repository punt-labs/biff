"""A resolved session for tests that run in no checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.domain.key_source import KeyTable
from biff.daemon.domain.role_source import RoleTable
from biff.daemon.operations.relays import ResolvedSession

if TYPE_CHECKING:
    from pathlib import Path

    from biff.wire.models import BiffConfig

__all__ = ["without_checkout"]


def without_checkout(config: BiffConfig, data_dir: Path) -> ResolvedSession:
    """Build the session of a caller with no team files, keys or marker to read."""
    return ResolvedSession(
        config=config,
        data_dir=data_dir,
        repo_root=None,
        roles=RoleTable.empty(),
        keys=KeyTable.empty(),
        activation=None,
    )
