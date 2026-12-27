"""Announce external manager changes made before the reversible installation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

import typer


class UpgradePreviewError(PermissionError):
    """A preview reached a change that a real run would make."""


@dataclass(frozen=True, slots=True)
class NativeUpgrade:
    """Name each external change as it starts; previews stop before it."""

    VERSION: ClassVar[str] = r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?"
    dry_run: bool

    class NewerReleaseError(PermissionError):
        """The installed plugin is newer than this installer."""

    def start(self, operation: str) -> None:
        """Stop a preview before the command, or report what is about to run."""
        if self.dry_run:
            raise UpgradePreviewError(f"would {operation}")
        typer.echo(f"Updating: {operation}")

    @staticmethod
    def stale(current: str, target: str) -> bool:
        """Only compare stable, three-component releases."""
        if not current or current == target:
            return False
        for version in (current, target):
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                raise PermissionError(f"cannot compare {current} with {target}")
        if tuple(map(int, current.split("."))) >= tuple(map(int, target.split("."))):
            raise NativeUpgrade.NewerReleaseError(
                f"kept {current}; refusing downgrade to {target}"
            )
        return True
