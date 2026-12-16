"""The port for the journal that undoes a failed activation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from pathlib import Path

    from biff.harness.incomplete_restores import IncompleteRestores

__all__ = ["ActivationJournal"]


class ActivationJournal(Protocol):
    """Records each write of an activation so a failure can undo them in reverse."""

    @property
    def incomplete(self) -> IncompleteRestores:
        """The restores that could not be completed, once the journal has exited."""
        ...

    def recording(self) -> AbstractContextManager[object]:
        """Return the context that undoes the recorded writes when its block raises."""
        ...

    def pop_all(self) -> object:
        """Keep every recorded write: the activation completed."""
        ...

    def apply[T](
        self,
        action: Callable[[], T],
        *paths: Path,
        lock: Path | None = None,  # None: no lock file guards this write
    ) -> T:
        """Run a write and register a rollback that preserves later file edits."""
        ...

    def apply_locked[T](self, action: Callable[[], T], *paths: Path) -> T:
        """Run a write that locks each file's sibling import lock."""
        ...
