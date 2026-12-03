"""Clean the legacy permission rules out of the settings file a scope does not own."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from biff._stdlib import git_query
from biff.plugins.claude_code.claude_permissions import ProjectPermissions

if TYPE_CHECKING:
    from pathlib import Path

    from biff.plugins.claude_code.permission_change import PermissionChange

__all__ = ["LegacyCleanup"]

_SHARED = ".claude/settings.json"
_LOCAL = ".claude/settings.local.json"
_STDERR_LIMIT = 200


@dataclass(frozen=True, slots=True)
class LegacyCleanup:
    """What a grant does about legacy rules in the *other* settings file.

    A checkout-local grant never writes the tracked ``settings.json``; it names
    the legacy rules left there. A project grant also cleans the ignored
    ``settings.local.json``, unless git tracks it (the user's to commit). A file
    that cannot be read, or a git that cannot answer, is named in the report
    (``notes``) and the grant still succeeds.
    """

    root: Path

    def after_grant(self, change: PermissionChange, *, local: bool) -> PermissionChange:
        """Apply the cleanup for the scope that just granted."""
        return self._project(change) if not local else self._local(change)

    def _local(self, change: PermissionChange) -> PermissionChange:
        try:
            left = ProjectPermissions(self.root).legacy_rules()
        except (OSError, ValueError) as exc:
            return self._skipped(change, _SHARED, f"cannot read it ({exc})")
        return replace(change, left_in_shared=left)

    def _project(self, change: PermissionChange) -> PermissionChange:
        local = ProjectPermissions(self.root, local=True)
        try:
            if not self._has_local_file():
                return change
            tracked = git_query(
                self.root, "ls-files", "-z", "--", f":(icase,literal){_LOCAL}"
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            why = f"cannot check whether git tracks it ({type(exc).__name__}: {exc})"
            return self._skipped(change, _LOCAL, why)
        if tracked.returncode != 0:
            stderr = tracked.stderr.decode(errors="replace").strip()[:_STDERR_LIMIT]
            code = tracked.returncode
            why = f"cannot check whether git tracks it (git exit {code}: {stderr})"
            return self._skipped(change, _LOCAL, why)
        try:
            is_tracked = self._names_local_file(tracked.stdout)
        except OSError as exc:
            why = f"cannot tell whether a differently spelled index entry is it ({exc})"
            return self._skipped(change, _LOCAL, why)
        if is_tracked:
            return self._left_tracked(change, local)
        cleaned = local.strip_legacy()
        if cleaned.error:
            return self._skipped(change, _LOCAL, cleaned.error)
        return replace(change, stripped=(*change.stripped, *cleaned.stripped))

    def _has_local_file(self) -> bool:
        """Return whether ``settings.local.json`` exists.

        ``Path.exists()`` answers false for every ``OSError`` on Python 3.14,
        which would hide an unreadable ``.claude`` directory; ``lstat`` lets
        any error but absence propagate.
        """
        try:
            os.lstat(self.root / _LOCAL)
        except (FileNotFoundError, NotADirectoryError):
            return False
        return True

    def _names_local_file(self, listing: bytes) -> bool:
        """Return whether an index entry in *listing* is ``settings.local.json``.

        git matched case-insensitively. An entry spelled another way names the
        file only where the filesystem folds the two spellings into one file; on
        a case-sensitive checkout it is a different file and ours is untracked.

        Raises:
            OSError: The filesystem cannot say whether the two paths are one file.
        """
        local = self.root / _LOCAL
        for raw in filter(None, listing.split(b"\0")):
            entry = os.fsdecode(raw)
            alias = self.root / entry
            if entry == _LOCAL or (alias.exists() and alias.samefile(local)):
                return True
        return False

    def _left_tracked(
        self, change: PermissionChange, local: ProjectPermissions
    ) -> PermissionChange:
        try:
            rules = local.legacy_rules()
        except (OSError, ValueError) as exc:
            return self._skipped(
                change, _LOCAL, f"git tracks it and it cannot be read ({exc})"
            )
        notes = tuple(
            f"Permission left in {_LOCAL}: {rule}; git tracks this file, "
            "so biff did not edit it"
            for rule in rules
        )
        return replace(change, notes=(*change.notes, *notes))

    @staticmethod
    def _skipped(change: PermissionChange, name: str, why: str) -> PermissionChange:
        note = f"Permission cleanup skipped for {name}: {why}"
        return replace(change, notes=(*change.notes, note))
