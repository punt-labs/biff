"""Restore local activation files if a later operation fails."""

from __future__ import annotations

import fcntl
import logging
import os
import stat
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

_logger = logging.getLogger("biff.enablement")


@dataclass(frozen=True, slots=True)
class _FileState:
    mode: int
    content: bytes | str

    @classmethod
    def read(cls, path: Path) -> _FileState | None:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return None
        if stat.S_ISLNK(mode):
            return cls(mode, str(path.readlink()))
        if not stat.S_ISREG(mode):
            return cls(mode, b"")
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            return cls(mode, handle.read())

    def restore(self, path: Path) -> None:
        if isinstance(self.content, str):
            path.unlink(missing_ok=True)
            path.symlink_to(self.content)
            return
        if not stat.S_ISREG(self.mode):
            return
        with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
            tmp = Path(temporary.name)
            try:
                temporary.write(self.content)
                temporary.flush()
                os.fchmod(temporary.fileno(), stat.S_IMODE(self.mode))
                tmp.replace(path)
            finally:
                tmp.unlink(missing_ok=True)


@dataclass(frozen=True, slots=True)
class _UndoWrite:
    path: Path
    before: _FileState | None
    written: _FileState | None
    lock: Path | None

    def restore(self) -> None:
        if self.before == self.written:
            return
        try:
            if self.path.parent.resolve() != self.path.parent:
                return
            with self._locked():
                self._restore_unchanged()
        except OSError:
            _logger.exception("Could not restore local activation file %s", self.path)

    @contextmanager
    def _locked(self) -> Generator[None]:
        if self.lock is None:
            yield
            return
        fd = os.open(self.lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _restore_unchanged(self) -> None:
        if _FileState.read(self.path) == self.written:
            if self.before is None:
                self.path.unlink(missing_ok=True)
            else:
                self.before.restore(self.path)


class ActivationWrites(ExitStack):
    """Record local writes individually and undo them in reverse order."""

    def apply[T](
        self, action: Callable[[], T], *paths: Path, lock: Path | None = None
    ) -> T:
        """Run a write and register a rollback that preserves later file edits."""
        if lock is not None:
            return self._apply_locked(action, dict.fromkeys(paths, lock))
        before = {path: _FileState.read(path) for path in paths}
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
        self, path: Path, original: _FileState | None, lock: Path | None = None
    ) -> None:
        try:
            written = _FileState.read(path)
        except OSError:
            _logger.exception(
                "Could not read local activation file %s after writing", path
            )
        else:
            self.callback(_UndoWrite(path, original, written, lock).restore)


_locked_write: ContextVar[tuple[ActivationWrites, dict[Path, Path]] | None] = (
    ContextVar("_locked_write", default=None)
)


@contextmanager
def capture_locked_write(path: Path) -> Generator[None]:
    """Journal an enrolled file while its writer holds the shared lock."""
    active = _locked_write.get()
    if active is None or (lock := active[1].get(path)) is None:
        yield
        return
    original = _FileState.read(path)
    try:
        yield
    finally:
        active[0].record(path, original, lock)
