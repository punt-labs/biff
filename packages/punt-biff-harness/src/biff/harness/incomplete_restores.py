"""The restores a rollback could not complete."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["IncompleteRestores"]


@dataclass(frozen=True, slots=True)
class IncompleteRestores:
    """The restores a rollback could not complete, each naming file and reason."""

    entries: tuple[str, ...] = ()

    def __bool__(self) -> bool:
        """Return whether any restore was left incomplete."""
        return bool(self.entries)

    def plus(self, note: str) -> IncompleteRestores:
        """Return these with *note* added, or these unchanged when *note* is empty."""
        return IncompleteRestores((*self.entries, note)) if note else self

    def summary(self) -> str:
        """Return the one line that tells the user what was left behind."""
        return "rollback incomplete: " + "; ".join(self.entries)
