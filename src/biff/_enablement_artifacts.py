"""Checkout artifact writes and fixed-label enablement diagnostics."""

from __future__ import annotations

import errno
import logging
import os
import stat
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff._stdlib import (
    Scope,
    enabled_marker_path,
    ensure_real_dir,
    remove_enabled_marker,
    scope_dir,
    write_enabled_marker,
)
from biff._vendored_guide import VendoredGuide
from biff.personal_targets import IGNORE_RULES

if TYPE_CHECKING:
    from pathlib import Path

_logger = logging.getLogger("biff.enablement")


@dataclass(frozen=True, slots=True)
class CheckoutArtifacts:
    """Own the ancillary guide and ignore artifacts for one checkout."""

    _root: Path
    scope: Scope

    @property
    def directory(self) -> Path:
        """Return the scope's tool-owned directory."""
        return scope_dir(self._root, self.scope)

    def put_flag(self, name: str) -> bool:
        """Create a regular flag without touching a current one."""
        ensure_real_dir(self._root, self.directory)
        flag = self.directory / name
        if flag.is_file(follow_symlinks=False):
            return False
        flag.unlink(missing_ok=True)
        flag.touch(exist_ok=False)
        return True

    def write_marker(self) -> bool:
        """Write the policy marker, reporting replacement of non-regular entries."""
        if self.scope == Scope.LOCAL:
            return self.put_flag("enabled")
        changed = not enabled_marker_path(self._root).is_file(follow_symlinks=False)
        write_enabled_marker(self._root)
        return changed

    def remove_marker(self) -> bool:
        """Remove the policy marker, reporting whether it was present."""
        if self.scope == Scope.LOCAL:
            marker = self.directory / "enabled"
            changed = marker.exists(follow_symlinks=False)
            marker.unlink(missing_ok=True)
            return changed
        changed = enabled_marker_path(self._root).exists(follow_symlinks=False)
        remove_enabled_marker(self._root)
        return changed

    def ignore_stray_locks(self) -> str:
        """Keep a lock file a failed project run left out of ``git status``.

        Returns:
            Why it could not, or an empty string. It never raises: it runs while
            a failure is in flight, and its own error must not replace that one.
        """
        claude = self._root / ".claude"
        try:
            if self.scope == Scope.PROJECT and any(claude.glob(".*.punt-import.lock")):
                self.ignore_locks()
        except (OSError, ValueError) as exc:
            _logger.warning("Could not ignore the settings lock file: %s", exc)
            return f"the settings lock file is not ignored by git ({exc})"
        return ""

    def ignore_locks(self) -> bool:
        """Append the local lock glob once, without following symlinks."""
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
            rules = set(text.splitlines())
            missing = [rule for rule in IGNORE_RULES if rule not in rules]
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
