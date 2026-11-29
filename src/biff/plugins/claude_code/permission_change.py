"""What a grant or revoke did to a project's ``.claude/settings.json``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

__all__ = ["SETTINGS_FILE", "PermissionChange"]

SETTINGS_FILE: Final = "settings.json"


@dataclass(frozen=True, slots=True)
class PermissionChange:
    """What a grant or revoke did to the project's ``.claude/settings.json``.

    ``changed`` lists the rules added (grant) or removed (revoke);
    ``stripped`` lists the legacy rules a grant dropped. An empty ``changed``
    and ``stripped`` with no ``error`` means the file already matched. ``error``
    explains why the file was left untouched, and ``fix`` says what the operator
    does about it.
    """

    changed: tuple[str, ...] = ()
    stripped: tuple[str, ...] = ()
    error: str = ""
    fix: str = ""
    settings: str = SETTINGS_FILE

    def lines(self, verb: str) -> list[str]:
        """Return one report line per changed rule, the refusal, or none."""
        if self.error:
            return [f"Permissions not changed: {self.error}"]
        return [
            *(f"Permission {verb} .claude/{self.settings}: {r}" for r in self.changed),
            *(
                f"Permission removed from .claude/{self.settings}: {r}"
                for r in self.stripped
            ),
        ]

    @classmethod
    def refused(cls, error: str, settings: str = SETTINGS_FILE) -> PermissionChange:
        """Return the change for a file left untouched because of *error*."""
        return cls(error=error, fix=f"Fix .claude/{settings}", settings=settings)
