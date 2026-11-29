"""Clean the legacy permission rules out of the settings file a scope does not own."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from biff._stdlib import git_query
from biff.plugins.claude_code.claude_permissions import ProjectPermissions

if TYPE_CHECKING:
    from pathlib import Path

    from biff.plugins.claude_code.permission_change import PermissionChange

__all__ = ["LegacyCleanup"]

_LOCAL = ".claude/settings.local.json"


@dataclass(frozen=True, slots=True)
class LegacyCleanup:
    """What a grant does about legacy rules in the *other* settings file.

    A checkout-local grant never writes the tracked ``settings.json``; it names
    the legacy rules left there. A project grant also cleans the ignored
    ``settings.local.json``, unless git tracks it (the user's to commit) or it
    cannot be parsed: either is named in the report and the grant still succeeds.
    """

    root: Path

    def after_local_grant(self, change: PermissionChange) -> PermissionChange:
        """Name the legacy rules still in the tracked ``settings.json``."""
        left = ProjectPermissions(self.root).legacy_rules()
        return replace(change, left_in_shared=left)

    def after_project_grant(self, change: PermissionChange) -> PermissionChange:
        """Clean ``settings.local.json`` too, or say why it was left alone."""
        if not (self.root / _LOCAL).exists(follow_symlinks=False):
            return change
        local = ProjectPermissions(self.root, local=True)
        tracked = git_query(self.root, "ls-files", "--", f":(literal){_LOCAL}")
        if tracked.returncode != 0:
            return self._skipped(change, "cannot check whether git tracks it")
        if tracked.stdout:
            notes = tuple(
                f"Permission left in {_LOCAL}: {rule}; git tracks this file, "
                "so biff did not edit it"
                for rule in local.legacy_rules()
            )
            return replace(change, notes=notes)
        cleaned = local.strip_legacy()
        if cleaned.error:
            return self._skipped(change, cleaned.error)
        return replace(change, stripped=(*change.stripped, *cleaned.stripped))

    @staticmethod
    def _skipped(change: PermissionChange, why: str) -> PermissionChange:
        note = f"Permission cleanup skipped for {_LOCAL}: {why}"
        return replace(change, notes=(note,))
