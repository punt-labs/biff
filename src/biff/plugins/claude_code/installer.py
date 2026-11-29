"""Claude Code's :class:`~biff.plugins.contract.Installer`."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, Self, final

from biff.plugins.claude_code.claude_md import UNCLOSED_FENCE, ClaudeMdImport
from biff.plugins.claude_code.claude_permissions import ProjectPermissions
from biff.plugins.claude_code.doctor_checks import DoctorChecks
from biff.plugins.claude_code.legacy_cleanup import LegacyCleanup
from biff.plugins.claude_code.permission_change import PermissionChange
from biff.plugins.claude_code.statusline import SETTINGS_PATH

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

    from biff.plugins.contract import CheckResult

__all__ = ["ClaudeCodeInstaller"]

_GUIDE_IMPORT: Final = "@.punt-labs/biff/CLAUDE.md"


@final
class ClaudeCodeInstaller:
    """What biff installs for Claude Code: permission rules, guide import, checks."""

    __slots__ = ()

    def __new__(cls) -> Self:
        """Create the installer; it holds no state."""
        return super().__new__(cls)

    def preflight(self, root: Path, *, local: bool = False) -> PermissionChange:
        """Refuse when ``CLAUDE.md`` ends inside an unclosed code fence."""
        if self._guide(root, local=local).append_would_be_fenced():
            host = "CLAUDE.local.md" if local else "CLAUDE.md"
            return PermissionChange(
                error=UNCLOSED_FENCE.replace("CLAUDE.md", host),
                fix=f"Close the code fence in {host}",
            )
        return PermissionChange()

    def grant(self, root: Path, *, local: bool = False) -> PermissionChange:
        """Add biff's rules, and clean the legacy ones the other settings file holds."""
        change = ProjectPermissions(root, local=local).grant()
        if change.error:
            return change
        cleanup = LegacyCleanup(root)
        if local:
            return cleanup.after_local_grant(change)
        return cleanup.after_project_grant(change)

    def revoke(
        self, root: Path, rules: Iterable[str] | None = None, *, local: bool = False
    ) -> PermissionChange:
        """Remove *rules* (default: all of biff's) from ``.claude/settings.json``."""
        return ProjectPermissions(root, local=local).revoke(rules)

    def register_guide(self, root: Path, *, local: bool = False) -> bool:
        """Append the ``@`` import of biff's guide to the repo's ``CLAUDE.md``."""
        return self._guide(root, local=local).register()

    def unregister_guide(self, root: Path, *, local: bool = False) -> bool:
        """Remove that import from ``CLAUDE.md``."""
        return self._guide(root, local=local).prune()

    def check(self, user_override: str | None) -> Iterable[CheckResult]:
        """Report the status line and what blocks channels (informational)."""
        return DoctorChecks(SETTINGS_PATH, os.environ, user_override).all()

    @staticmethod
    def _guide(root: Path, *, local: bool) -> ClaudeMdImport:
        if local:
            return ClaudeMdImport(
                root / "CLAUDE.local.md", "@.punt-labs/local/biff/CLAUDE.md"
            )
        return ClaudeMdImport(root / "CLAUDE.md", _GUIDE_IMPORT)
