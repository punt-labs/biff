"""Consent for external manager changes before the reversible installation."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import ClassVar


class UpgradeDecisionError(PermissionError):
    """The operator declined an action or requested a preview."""


@dataclass(frozen=True, slots=True)
class NativeUpgrade:
    """One decision per command, with no interactive work during previews."""

    VERSION: ClassVar[str] = r"[0-9]+\.[0-9]+\.[0-9]+(?:[-+][a-zA-Z0-9.-]+)?"
    confirm: Callable[[str], bool]
    dry_run: bool

    def authorize(self, operation: str) -> None:
        """Stop before the command if consent is missing."""
        if self.dry_run:
            raise UpgradeDecisionError(f"would {operation}")
        if not self.confirm(f"{operation}? External change; no rollback."):
            raise UpgradeDecisionError(f"declined to {operation}")

    @staticmethod
    def stale(current: str, target: str) -> bool:
        """Only compare stable, three-component releases."""
        if not current or current == target:
            return False
        for version in (current, target):
            if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
                raise PermissionError(f"cannot compare {current} with {target}")
        if tuple(map(int, current.split("."))) >= tuple(map(int, target.split("."))):
            raise PermissionError(f"kept {current}; refusing downgrade to {target}")
        return True
