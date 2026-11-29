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
    ``stripped`` lists the legacy rules a grant dropped, each with the settings
    file it left. ``left_in_shared`` lists legacy rules a checkout-local grant
    found in the tracked ``settings.json`` and did not touch. An empty
    ``changed`` and ``stripped`` with no ``error`` means the files already
    matched. ``notes`` are report lines for files biff chose not to edit.
    ``error`` explains why the file was left untouched, and ``fix``
    says what the operator does about it.
    """

    changed: tuple[str, ...] = ()
    stripped: tuple[tuple[str, str], ...] = ()
    left_in_shared: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    error: str = ""
    fix: str = ""
    settings: str = SETTINGS_FILE

    @property
    def touched(self) -> bool:
        """Whether the run added, removed or stripped any rule."""
        return bool(self.changed or self.stripped)

    def lines(self, verb: str) -> list[str]:
        """Return one report line per changed rule, the refusal, or none."""
        if self.error:
            return [f"Permissions not changed: {self.error}"]
        return [
            *(f"Permission {verb} .claude/{self.settings}: {r}" for r in self.changed),
            *(f"Permission removed from .claude/{f}: {r}" for f, r in self.stripped),
            *(
                f"Permission left in .claude/{SETTINGS_FILE}: {r}; "
                "run biff enable --scope project to remove it"
                for r in self.left_in_shared
            ),
            *self.notes,
        ]

    @classmethod
    def refused(cls, error: str, settings: str = SETTINGS_FILE) -> PermissionChange:
        """Return the change for a file left untouched because of *error*."""
        return cls(error=error, fix=f"Fix .claude/{settings}", settings=settings)
