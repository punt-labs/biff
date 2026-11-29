"""Restore local activation files if a later operation fails."""

from __future__ import annotations

import logging
import sys
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, Self

from biff._enablement_rollback.undo import Capture, FileState, UndoWrite

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from types import TracebackType

__all__ = ["ActivationWrites", "capture_locked_write"]

_logger = logging.getLogger("biff.enablement")


class ActivationWrites(ExitStack):
    """Record local writes individually and undo them in reverse order.

    A restore that cannot be completed is logged, collected, and summarised on
    stderr as ``rollback incomplete: <file>: <why>; ...`` when the stack exits.
    """

    _incomplete: list[str]

    def __new__(cls) -> Self:
        """Create an empty journal."""
        self = super().__new__(cls)
        self._incomplete = []
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> bool | None:
        """Undo the writes, then say so on stderr if any could not be undone."""
        handled = super().__exit__(exc_type, exc_value, traceback)
        if self._incomplete:
            summary = "; ".join(self._incomplete)
            sys.stderr.write(f"rollback incomplete: {summary}\n")
        return handled

    def apply[T](
        self, action: Callable[[], T], *paths: Path, lock: Path | None = None
    ) -> T:
        """Run a write and register a rollback that preserves later file edits."""
        if lock is not None:
            return self._apply_locked(action, dict.fromkeys(paths, lock))
        before = {path: FileState.read(path) for path in paths}
        try:
            return action()
        finally:
            for path, original in before.items():
                self.record(path, original)

    def apply_locked[T](self, action: Callable[[], T], *paths: Path) -> T:
        """Run a write that locks each file's sibling ``.<name>.punt-import.lock``."""
        locks = {p: p.with_name(f".{p.name}.punt-import.lock") for p in paths}
        return self._apply_locked(action, locks)

    def _apply_locked[T](self, action: Callable[[], T], locks: dict[Path, Path]) -> T:
        token = _locked_write.set((self, locks))
        try:
            return action()
        finally:
            _locked_write.reset(token)

    def record(
        self,
        path: Path,
        original: FileState | None,
        lock: Path | None = None,
        capture: Capture | None = None,
        created: tuple[Path, ...] = (),
    ) -> None:
        try:
            written = FileState.read(path)
        except OSError as exc:
            why = f"written but unreadable afterwards ({exc}); it cannot be restored"
            _logger.warning("Could not journal local activation file %s: %s", path, why)
            self.callback(self._incomplete.append, f"{path}: {why}")
            return
        undo = capture.undo_by_rule if capture is not None else None
        self.callback(
            UndoWrite(path, original, written, lock, undo, created).restore,
            self._incomplete,
        )


_locked_write: ContextVar[tuple[ActivationWrites, dict[Path, Path]] | None] = (
    ContextVar("_locked_write", default=None)
)


@contextmanager
def capture_locked_write(
    path: Path, created: tuple[Path, ...] = ()
) -> Generator[Capture]:
    """Journal an enrolled file while its writer holds the shared lock.

    *created* are the lock file and directory this write made, removed after a
    complete restore. The writer may set ``undo_by_rule`` on what is yielded so a
    file edited since can be put right rule by rule.
    """
    capture = Capture()
    active = _locked_write.get()
    if active is None or (lock := active[1].get(path)) is None:
        yield capture
        return
    original = FileState.read(path)
    try:
        yield capture
    finally:
        active[0].record(path, original, lock, capture, created)
