"""Build the daemon's spill over the files and key it keeps on this host."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.spill import Spill
from biff.daemon.stores.seed_key import SeedKey
from biff.daemon.stores.spill_file import SpillFile

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["SpillWiring"]


@final
class SpillWiring:
    """Names where the spill, its fallback and the relay-seed key live."""

    __slots__ = ("_data_dir", "_run_dir")

    _data_dir: Path
    _run_dir: Path

    def __new__(cls, data_dir: Path, run_dir: Path) -> Self:
        """Keep the spill in *data_dir*, falling back to *run_dir*.

        The relay-seed key lives in *run_dir*, beside the daemon's own files.
        """
        self = super().__new__(cls)
        self._data_dir = data_dir
        self._run_dir = run_dir
        return self

    def build(self) -> Spill:
        """Return the spill over those files and that key."""
        return Spill(
            SpillFile(
                self._data_dir / "handback-spill.json",
                self._run_dir / "handback-spill.json",
            ),
            SeedKey(self._run_dir / "relay-seed.key"),
        )
