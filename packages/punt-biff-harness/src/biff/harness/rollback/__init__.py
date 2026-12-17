"""Restore local activation files if a later operation fails."""

from __future__ import annotations

import logging
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.harness.incomplete_restores import IncompleteRestores
from biff.harness.rollback.undo import Capture, FileState, UndoWrite

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

__all__ = ["ActivationWrites"]

_logger = logging.getLogger(__name__)


@final
class _LockScope:
    """The files the current task may journal, and the lock each is written under."""

    __slots__ = ("_journal",)

    _journal: ActivationWrites
    # The journal and the files each writer may journal, for the current task.
    _active: ClassVar[ContextVar[tuple[ActivationWrites, dict[Path, Path]] | None]] = (
        ContextVar("_active", default=None)
    )

    def __new__(cls, journal: ActivationWrites) -> Self:
        """Bind the scope to the journal its writes are recorded in."""
        self = super().__new__(cls)
        self._journal = journal
        return self

    @classmethod
    def enrolled(cls, path: Path) -> tuple[ActivationWrites, Path] | None:
        """Return the journal and lock enrolling ``path`` in this task, if any."""
        active = cls._active.get()
        if active is None or (lock := active[1].get(path)) is None:
            return None
        return active[0], lock

    def run[T](self, action: Callable[[], T], locks: dict[Path, Path]) -> T:
        """Run ``action`` with ``locks`` enrolled for the journal."""
        token = _LockScope._active.set((self._journal, locks))
        try:
            return action()
        finally:
            _LockScope._active.reset(token)


class ActivationWrites(ExitStack):
    """Record local writes individually and undo them in reverse order.

    A restore that cannot be completed is logged and collected; :attr:`incomplete`
    returns them for the caller to tell the user.
    """

    _incomplete: list[str]
    _scope: _LockScope

    def __new__(cls) -> Self:
        """Create an empty journal."""
        self = super().__new__(cls)
        self._incomplete = []
        self._scope = _LockScope(self)
        return self

    @property
    def incomplete(self) -> IncompleteRestores:
        """The restores that could not be completed, once the stack has exited."""
        return IncompleteRestores(tuple(self._incomplete))

    def recording(self) -> Self:
        """Return the context that undoes the recorded writes when its block raises.

        Notes left by an earlier recording are dropped: the journal describes one.
        """
        self._incomplete.clear()
        return self

    def apply[T](
        self, action: Callable[[], T], *paths: Path, lock: Path | None = None
    ) -> T:
        """Run a write and register a rollback that preserves later file edits."""
        if lock is not None:
            return self._scope.run(action, dict.fromkeys(paths, lock))
        before = {path: FileState.read(path) for path in paths}
        try:
            return action()
        finally:
            for path, original in before.items():
                self.record(path, original)

    def apply_locked[T](self, action: Callable[[], T], *paths: Path) -> T:
        """Run a write that locks each file's sibling ``.<name>.punt-import.lock``."""
        locks = {p: p.with_name(f".{p.name}.punt-import.lock") for p in paths}
        return self._scope.run(action, locks)

    def record(
        self,
        path: Path,
        original: FileState | None,
        lock: Path | None = None,
        capture: Capture | None = None,
    ) -> None:
        """Register the undo of a write to *path* that began from *original*.

        The file is read as it is now. One that cannot be read is noted in the
        incomplete restores instead, because its written state is unknown.
        """
        try:
            written = FileState.read(path)
        except OSError as exc:
            why = f"written but unreadable afterwards ({exc}); it cannot be restored"
            _logger.warning("Could not journal local activation file %s: %s", path, why)
            self.callback(self._incomplete.append, f"{path}: {why}")
            return
        undo = capture.undo_by_rule if capture is not None else None
        self.callback(
            UndoWrite(path, original, written, lock, undo).restore,
            self._incomplete,
        )

    @classmethod
    @contextmanager
    def capture_locked(cls, path: Path) -> Generator[Capture]:
        """Journal an enrolled file while its writer holds the shared lock.

        The writer may call ``on_edit`` on what is yielded so a file edited since
        can be put right rule by rule. The lock file is never removed on rollback:
        other processes may hold or open it, and unlinking it would let two
        writers lock different files.
        """
        capture = Capture()
        enrolled = _LockScope.enrolled(path)
        if enrolled is None:
            yield capture
            return
        journal, lock = enrolled
        original = FileState.read(path)
        try:
            yield capture
        finally:
            journal.record(path, original, lock, capture)
