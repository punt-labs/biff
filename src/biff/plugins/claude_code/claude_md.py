"""Register/prune biff's user-scope ``@``-import line in ``~/.claude/CLAUDE.md``.

Per punt-kit ``tool-enable-disable.md`` §2.4-2.6: a global tool registers
exactly one *bare* ``@``-import line pointing at a file it owns entirely.
Composition happens at read time, when Claude Code resolves the import — never
at write time. This module owns only that single line; every other byte of the
user's ``CLAUDE.md`` is preserved verbatim.

It ports the atomic / symlink-resolving / byte-preserving write correctness of
vox's reference ``AtomicFile`` (``punt-labs/vox``,
``src/punt_vox/atomic_file.py``) and adds the §2.4 exclusive lock plus the
bare-line match rules (terminator-insensitive, code-block-aware). The
managed-section *marker* model that vox still carries is explicitly retired by
§2.1 / §2.11, so it is not ported.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from biff._enablement_rollback import ActivationWrites
from biff.plugins.claude_code.claude_md_lines import (
    UNCLOSED_FENCE,
    ImportLines,
    MarkdownText,
)

if TYPE_CHECKING:
    from collections.abc import Generator

__all__ = ["ClaudeMdImport"]

_NEW_FILE_MODE = 0o644


@final
class ClaudeMdImport:
    """Owns a single bare ``@``-import line inside a host ``CLAUDE.md``.

    The read-modify-write is serialized by an exclusive ``flock`` on a sibling
    lock file (§2.4 mandates the lock for every shared host-file mutation), and
    each write lands atomically so an interrupted write never corrupts the
    user's hand-authored file.
    """

    __slots__ = ("_host", "_lines", "_lock_path")

    _host: Path
    _lock_path: Path
    _lines: ImportLines

    def __new__(cls, host_path: Path, import_line: str) -> Self:
        """Create an import manager for the selected CLAUDE.md file.

        Raises:
            ValueError: The import line is empty, multiline, or not an @ import.
        """
        lines = ImportLines(import_line)
        self = super().__new__(cls)
        self._host = host_path
        self._lines = lines
        # Sibling lock file — a lock on the target itself would race the atomic
        # rename that replaces it, so serialize on a stable neighbour instead.
        # The name is tool-AGNOSTIC (``punt-import``, not ``biff-import``): vox,
        # quarry, and biff all mutate the same ~/.claude/CLAUDE.md (§2.6), so a
        # biff-specific lock would only exclude biff-vs-biff and a concurrent
        # `vox install` would clobber it. All punt CLIs must take this same lock.
        self._lock_path = host_path.parent / f".{host_path.name}.punt-import.lock"
        return self

    def is_registered(self) -> bool:
        """Return ``True`` when the import line is present at top level.

        A pure read — no lock needed, since every write lands atomically and a
        read therefore never observes a torn file.
        """
        return self._lines.present(self._read())

    def append_would_be_fenced(self) -> bool:
        """Return ``True`` when :meth:`register` would append into an open fence.

        :meth:`register` appends at the end of the file, so an import added
        after a fence that never closes would be inert while ``enable``
        reported success. An import already present at top level is left
        alone, so it never is. Callers check this before changing anything.
        """
        if not self._host.is_file():
            return False
        text = self._read()
        return not self._lines.present(text) and MarkdownText.is_left_open(text)

    def register(self) -> bool:
        """Append the import line if absent. Return ``True`` if the file changed.

        Idempotent: a line already present (net of its terminator, top-level
        only) is a no-op, so re-running ``install`` never duplicates it.
        Raises :class:`ValueError` instead of appending an inert line after a
        fence that never closes.
        """
        with self._locked(), ActivationWrites.capture_locked(self._host.resolve()):
            text = self._read()
            if self._lines.present(text):
                return False
            if MarkdownText.is_left_open(text):
                raise ValueError(UNCLOSED_FENCE)
            self._write(self._lines.inserted(text))
            return True

    def prune(self) -> bool:
        """Remove every top-level occurrence. Return ``True`` if the file changed.

        Collapses an accidental duplicate to zero and leaves any inert copy
        inside a code block untouched.
        """
        with self._locked():
            text = self._read()
            new_text = self._lines.removed(text)
            if new_text == text:
                return False
            self._write(new_text)
            return True

    # ── I/O ────────────────────────────────────────────────────────────

    @contextmanager
    def _locked(self) -> Generator[None]:
        """Hold an exclusive lock on the sibling lock file for the whole RMW."""
        self._lock_path.parent.mkdir(parents=True, exist_ok=True)
        with self._lock_path.open("a", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    def _read(self) -> str:
        """Return the host file verbatim, or ``""`` when it does not exist.

        ``newline=""`` disables universal-newline translation so a read/write
        round-trip keeps LF, CRLF, and lone-CR endings byte-identical.
        ``errors="surrogateescape"`` makes the read byte-faithful for a host
        that is *not* valid UTF-8 (a hand-authored ``CLAUDE.md`` may hold
        latin-1 or mixed bytes): invalid bytes decode to lone surrogates and
        :meth:`_write` restores them, so a non-UTF-8 host neither crashes the
        read (``UnicodeDecodeError`` is a ``ValueError``, not ``OSError``) nor
        is corrupted on write-back.
        """
        if not self._host.is_file():
            return ""
        return self._host.read_text(
            encoding="utf-8", newline="", errors="surrogateescape"
        )

    def _write(self, text: str) -> None:
        """Replace the host file's contents with *text* atomically.

        Writes a temp file in the target's own directory, ``fsync``s it, then
        ``os.replace``s it over the target — an interrupted write leaves the
        original untouched. A symlinked path is resolved so the rename updates
        the real file and preserves the link; the existing mode is preserved.
        """
        target = self._host.resolve() if self._host.is_symlink() else self._host
        directory = target.parent
        directory.mkdir(parents=True, exist_ok=True)
        mode = (
            stat.S_IMODE(target.stat().st_mode) if target.is_file() else _NEW_FILE_MODE
        )
        fd, tmp_name = tempfile.mkstemp(
            dir=directory, prefix=f".{target.name}.", suffix=".tmp"
        )
        tmp = Path(tmp_name)
        try:
            # surrogateescape mirrors _read: a lone surrogate produced by
            # decoding an invalid host byte is written back as that exact byte.
            handle = os.fdopen(
                fd, "w", encoding="utf-8", newline="", errors="surrogateescape"
            )
        except BaseException:
            os.close(fd)
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise
        try:
            with handle:
                handle.write(text)
                handle.flush()
                os.fsync(handle.fileno())
            # os.replace preserves the temp's 0600 mkstemp mode, so stamp the
            # intended mode before the rename or an existing 0644 file drops.
            tmp.chmod(mode)
            tmp.replace(target)
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
            raise
