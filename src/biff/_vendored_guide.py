"""Ownership and deposition of Biff's vendored checkout guide."""

from __future__ import annotations

import importlib.resources
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff._stdlib import (
    ensure_real_dir,
    exists_nofollow,
    is_file_nofollow,
)

if TYPE_CHECKING:
    from pathlib import Path

_logger = logging.getLogger("biff.enablement")


@dataclass(frozen=True, slots=True)
class VendoredGuide:
    """The guide and its ownership inventory for a single activation scope."""

    root: Path
    directory: Path
    legacy_ownership: bool

    @property
    def paths(self) -> tuple[Path, Path]:
        """Return the guide and its inventory, in that order."""
        return self.directory / "CLAUDE.md", self.directory / "vendored-files"

    def validate(self, *, refresh: bool) -> None:
        """Check the guide path and, for a refresh, its vendored ownership."""
        guide, inventory = self.paths
        occupied = exists_nofollow(guide)
        if occupied and not is_file_nofollow(guide):
            msg = f"Expected a regular vendored guide: {guide}"
            raise ValueError(msg)
        if (
            refresh
            and occupied
            and not self.legacy_ownership
            and not exists_nofollow(inventory)
        ):
            msg = f"Vendored ownership conflict: {guide} has no inventory"
            raise ValueError(msg)
        if refresh and exists_nofollow(inventory):
            self._validate_inventory(guide, inventory, occupied=occupied)

    @staticmethod
    def _validate_inventory(guide: Path, inventory: Path, *, occupied: bool) -> None:
        if not is_file_nofollow(inventory):
            msg = f"Cannot read vendored inventory: {inventory}"
            raise ValueError(msg)
        previous = set(inventory.read_text(encoding="utf-8").splitlines())
        if previous - {guide.name} or (occupied and guide.name not in previous):
            msg = f"Vendored ownership conflict: {guide} and {inventory}"
            raise ValueError(msg)

    def deposit(self, *, refresh: bool) -> bool:
        """Deposit a missing guide or refresh a previously owned one."""
        self.validate(refresh=refresh)
        guide, inventory = self.paths
        exists = exists_nofollow(guide)
        if exists and not refresh:
            return False
        want = (
            importlib.resources.files("biff.data")
            .joinpath("user-claude.md")
            .read_bytes()
        )
        ensure_real_dir(self.root, self.directory)
        changed = self._write_guide(guide, inventory, want, exists=exists)
        if not exists_nofollow(inventory):
            with inventory.open("x", encoding="utf-8") as handle:
                handle.write(f"{guide.name}\n")
        return changed

    @staticmethod
    def _write_guide(
        guide: Path, inventory: Path, want: bytes, *, exists: bool
    ) -> bool:
        if exists and guide.read_bytes() == want:
            return False
        if exists and not inventory.exists():
            _logger.warning("Refreshing previously deposited guide: %s", guide)
        guide.write_bytes(want)
        return True
