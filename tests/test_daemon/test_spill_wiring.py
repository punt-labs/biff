"""The wiring that builds the daemon's spill over its files and relay-seed key."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.stores.spill_wiring import SpillWiring

if TYPE_CHECKING:
    from pathlib import Path


def test_built_spill_starts_with_nothing_pending_and_makes_no_files(
    tmp_path: Path,
) -> None:
    spill = SpillWiring(tmp_path / "data", tmp_path / "run").build()

    assert spill.pending() == 0
    assert not (tmp_path / "data").exists()
    assert not (tmp_path / "run").exists()
