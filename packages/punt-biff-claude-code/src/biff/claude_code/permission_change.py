"""What a grant or revoke did to a project's ``.claude/settings.json``."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

__all__ = ["SETTINGS_FILE", "PermissionChange"]

SETTINGS_FILE: Final = "settings.json"


@dataclass(frozen=True, slots=True)
class PermissionChange:
    """What a grant or revoke did to the project's ``.claude/settings.json``.

    ``changed`` lists the rules added (grant) or removed (revoke). ``retired``
    lists the rules removed although the run was not a revoke. Both empty with
    no ``error`` means the file already matched. ``error``
    explains why the file was left untouched, and ``fix`` says what the
    operator does about it.
    """

    changed: tuple[str, ...] = ()
    error: str = ""
    fix: str = ""
    settings: str = SETTINGS_FILE
    retired: tuple[str, ...] = ()

    @property
    def touched(self) -> bool:
        """Whether the run added or removed any rule."""
        return bool(self.changed or self.retired)

    def lines(self, verb: str) -> list[str]:
        """Return one report line per added or removed rule, the refusal, or none."""
        if self.error:
            return [f"Permissions not changed: {self.error}"]
        where = f".claude/{self.settings}"
        return [
            *(f"Permission removed from {where}: {r}" for r in self.retired),
            *(f"Permission {verb} {where}: {r}" for r in self.changed),
        ]

    @classmethod
    def refused(cls, error: str, settings: str = SETTINGS_FILE) -> PermissionChange:
        """Return the change for a file left untouched because of *error*."""
        return cls(error=error, fix=f"Fix .claude/{settings}", settings=settings)
