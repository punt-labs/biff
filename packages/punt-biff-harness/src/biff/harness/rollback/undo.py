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
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

__all__ = ["Capture", "FileState", "UndoWrite"]

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class FileState:
    """A file as it stood: its mode, and its content or the target of a link."""

    mode: int
    content: bytes | str

    @classmethod
    def read(cls, path: Path) -> FileState | None:
        """Return the state of *path*, or ``None`` when it does not exist.

        A link is recorded by its target and never followed. A file that is
        neither regular nor a link keeps its mode and has no content.
        """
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
        """Put this state back at *path*.

        A link is made again, and a regular file is replaced in one step with its
        mode. A file of any other kind is left alone.
        """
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


@final
class Capture:
    """The setter a writer is handed to say how an edited file can be put right."""

    __slots__ = ("_undo_by_rule",)

    _undo_by_rule: Callable[[], None] | None

    def __new__(cls) -> Self:
        """Create a capture that knows no rule-by-rule undo yet."""
        self = super().__new__(cls)
        self._undo_by_rule = None
        return self

    def on_edit(self, undo: Callable[[], None]) -> None:
        """Record *undo*, which puts biff's change right in an edited file."""
        self._undo_by_rule = undo

    @property
    def undo_by_rule(self) -> Callable[[], None] | None:
        """The rule-by-rule undo, if the writer gave one."""
        return self._undo_by_rule


@dataclass(frozen=True, slots=True)
class UndoWrite:
    """One write biff made to a file, with what it takes to put the file back."""

    path: Path
    before: FileState | None
    written: FileState | None
    lock: Path | None
    undo_by_rule: Callable[[], None] | None = None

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
                current = FileState.read(self.path)
                is_unedited = current == self.written
                if is_unedited:
                    self._put_back()
            if current is None and not is_unedited:
                self._gone(incomplete)
            elif not is_unedited:
                self._merge_back(incomplete)
        except Exception as exc:
            # A boundary: one file's failure must not mask the enable failure that
            # started the rollback or skip the entries still to be undone.
            _logger.exception("Unexpected failure restoring %s", self.path)
            self._left(incomplete, f"the restore failed ({exc!r})")

    def _left(self, incomplete: list[str], why: str) -> None:
        incomplete.append(f"{self.path}: {why}")
        _logger.warning("Could not fully restore %s: %s", self.path, why)

    def _gone(self, incomplete: list[str]) -> None:
        """Report a file deleted since biff wrote it; it is not recreated."""
        if self.before is not None:
            self._left(
                incomplete,
                "deleted since biff wrote it; not recreated, so not restored",
            )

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
