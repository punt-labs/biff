"""Checkout artifact writes and fixed-label enablement diagnostics."""

from __future__ import annotations

import errno
import logging
import os
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.commands.personal_targets import IGNORE_RULES, LOCK_IGNORE_RULE
from biff.commands.vendored_guide import VendoredGuide
from biff.wire._entry import Entry
from biff.wire._stdlib import (
    effective_marker,
    ensure_real_dir,
    is_enabled,
    write_enabled_marker,
)
from biff.wire.git_repo import git_query
from biff.wire.marker_paths import Scope, enabled_marker_path, scope_dir

if TYPE_CHECKING:
    from pathlib import Path

_logger = logging.getLogger("biff.commands.enablement")


@dataclass(frozen=True, slots=True)
class CheckoutArtifacts:
    """Own the ancillary guide and ignore artifacts for one checkout."""

    _root: Path
    scope: Scope

    @property
    def directory(self) -> Path:
        """Return the scope's tool-owned directory."""
        return scope_dir(self._root, self.scope)

    @property
    def disabled(self) -> Path:
        """Return the flag that turns this scope off."""
        return self.directory / "disabled"

    @staticmethod
    def present(flag: Path) -> bool:
        """Return whether *flag* exists, raising when its directory is unreadable."""
        return Entry(flag).exists

    @staticmethod
    def holds_file(path: Path) -> bool:
        """Return whether *path* is a regular file, raising when it cannot be told."""
        return Entry(path).is_file

    @staticmethod
    def project_scope_active(root: Path) -> bool:
        """Return whether the shared marker is what enables biff in *root*.

        Raises:
            OSError: A marker's directory cannot be searched.
        """
        return is_enabled(root) and effective_marker(root)[1] == enabled_marker_path(
            root
        )

    def put_flag(self, name: str) -> bool:
        """Create a regular flag without touching a current one."""
        ensure_real_dir(self._root, self.directory)
        flag = self.directory / name
        if Entry(flag).is_file:
            return False
        flag.unlink(missing_ok=True)
        flag.touch(exist_ok=False)
        return True

    def write_marker(self) -> bool:
        """Write the policy marker, reporting replacement of non-regular entries."""
        if self.scope == Scope.LOCAL:
            return self.put_flag("enabled")
        changed = not Entry(enabled_marker_path(self._root)).is_file
        write_enabled_marker(self._root)
        return changed

    def remove_marker(self) -> bool:
        """Remove the policy marker, reporting whether it was present."""
        marker = self.directory / "enabled"
        changed = Entry(marker).exists
        marker.unlink(missing_ok=True)
        return changed

    def ignore_stray_locks(self) -> str:
        """Keep a lock file a failed project run left out of ``git status``.

        It does the least that works: nothing when git already ignores every lock,
        otherwise only the lock's own rule, never the whole set of project rules.

        Returns:
            Why it could not, or an empty string. It never raises: it runs while
            a failure is in flight, and its own error must not replace that one.
        """
        if self.scope != Scope.PROJECT:
            return ""
        try:
            locks = sorted((self._root / ".claude").glob(".*.punt-import.lock"))
            if any(not self._is_ignored(lock) for lock in locks):
                self._append_ignore((LOCK_IGNORE_RULE,))
        except (OSError, ValueError) as exc:
            _logger.warning("Could not ignore the settings lock file: %s", exc)
            return f"the settings lock file is not ignored by git ({exc})"
        return ""

    def _is_ignored(self, path: Path) -> bool:
        """Return whether git ignores *path*.

        Raises:
            ValueError: git cannot say.
        """
        relative = path.relative_to(self._root).as_posix()
        result = git_query(self._root, "check-ignore", "-q", "--", relative)
        if result.returncode not in {0, 1}:
            msg = f"git check-ignore failed ({result.returncode}) for {relative}"
            raise ValueError(msg)
        return result.returncode == 0

    def ignore_locks(self) -> bool:
        """Append the local lock glob once, without following symlinks."""
        return self._append_ignore(IGNORE_RULES)

    def _append_ignore(self, rules: tuple[str, ...]) -> bool:
        """Append the missing *rules* to ``.gitignore``, without following links."""
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            fd = os.open(self._root / ".gitignore", flags, 0o644)
        except OSError as exc:
            if exc.errno == errno.ELOOP:
                return False
            raise
        with os.fdopen(fd, "r+b") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return False
            text = handle.read().decode("utf-8", errors="replace")
            present = set(text.splitlines())
            missing = [rule for rule in rules if rule not in present]
            if not missing:
                return False
            sep = "\n" if text and not text.endswith("\n") else ""
            handle.write(f"{sep}{'\n'.join(missing)}\n".encode())
        return True

    @property
    def guide(self) -> VendoredGuide:
        """Return the guide owned by this scope."""
        return VendoredGuide(self._root, self.directory, self.scope == Scope.PROJECT)

    @staticmethod
    def report(operation: str, changes: dict[str, bool]) -> None:
        """Log only caller-supplied fixed labels, not artifact contents or paths."""
        _logger.info(
            "Enablement operation=%s outcome=%s changes=%s",
            operation,
            "changed" if any(changes.values()) else "unchanged",
            ",".join(label for label, changed in changes.items() if changed) or "none",
        )
