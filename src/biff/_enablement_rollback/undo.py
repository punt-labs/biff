"""One journaled file write and how to undo it."""

from __future__ import annotations

import fcntl
import logging
import os
import stat
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

__all__ = ["Capture", "FileState", "UndoWrite"]

_logger = logging.getLogger("biff.enablement")


@dataclass(frozen=True, slots=True)
class FileState:
    mode: int
    content: bytes | str

    @classmethod
    def read(cls, path: Path) -> FileState | None:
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


@dataclass(slots=True)
class Capture:
    """What a writer tells the journal so an edited file can still be put right."""

    undo_by_rule: Callable[[], None] | None = None


@dataclass(frozen=True, slots=True)
class UndoWrite:
    path: Path
    before: FileState | None
    written: FileState | None
    lock: Path | None
    undo_by_rule: Callable[[], None] | None = None
    created: tuple[Path, ...] = ()

    def restore(self, incomplete: list[str]) -> None:
        """Put the file back, or say in *incomplete* what could not be."""
        if self.before == self.written:
            _logger.debug("Nothing to restore for %s: it was left unchanged", self.path)
            return
        try:
            if self.path.parent.resolve() != self.path.parent:
                self._left(incomplete, "its directory is reached through a link")
                return
            with self._locked():
                is_unedited = FileState.read(self.path) == self.written
                if is_unedited:
                    self._put_back()
            if is_unedited:
                self._remove_created()
            else:
                self._merge_back(incomplete)
        except (OSError, ValueError) as exc:
            self._left(incomplete, f"the restore failed ({exc})")

    def _left(self, incomplete: list[str], why: str) -> None:
        incomplete.append(f"{self.path}: {why}")
        _logger.warning("Could not fully restore %s: %s", self.path, why)

    def _merge_back(self, incomplete: list[str]) -> None:
        """Undo biff's change rule by rule in a file edited since biff wrote it."""
        if self.undo_by_rule is None:
            self._left(incomplete, "edited since biff wrote it; left as it is")
            return
        self.undo_by_rule()
        _logger.info(
            "Restored %s rule by rule: it was edited after biff wrote it", self.path
        )

    def _put_back(self) -> None:
        if self.before is None:
            self.path.unlink(missing_ok=True)
        else:
            self.before.restore(self.path)

    def _remove_created(self) -> None:
        """Remove the lock file and directory this run created, if now empty."""
        for made in self.created:
            try:
                if made.is_dir():
                    made.rmdir()
                else:
                    made.unlink()
            except FileNotFoundError:
                continue
            except OSError as exc:
                _logger.debug("Left %s in place: %s", made, exc)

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
