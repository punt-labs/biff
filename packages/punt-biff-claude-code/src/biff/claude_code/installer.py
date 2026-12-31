"""Claude Code's :class:`~biff.harness.contract.Installer`."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Final, Self, final

from biff.claude_code.claude_md import ClaudeMdImport
from biff.claude_code.claude_md_lines import UNCLOSED_FENCE
from biff.claude_code.claude_permissions import ProjectPermissions
from biff.claude_code.doctor_checks import DoctorChecks
from biff.claude_code.permission_change import PermissionChange
from biff.claude_code.statusline import SETTINGS_PATH

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from pathlib import Path

    from biff.harness.contract import CheckResult, PermissionReport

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
        """Add biff's rules to the settings file of the scope."""
        return ProjectPermissions(root, local=local).grant()

    def revoke(self, root: Path, *, local: bool = False) -> PermissionChange:
        """Remove all of biff's rules from the settings file of the scope."""
        return ProjectPermissions(root, local=local).revoke()

    def retire(
        self, root: Path, prepare: Callable[[], None], *, local: bool = False
    ) -> PermissionChange:
        """Remove the rules biff no longer grants, after *prepare*."""
        return ProjectPermissions(root, local=local).retire(prepare)

    def rollback(
        self, root: Path, granted: PermissionReport, *, local: bool = False
    ) -> PermissionChange:
        """Reverse what :meth:`grant` reported in *granted*."""
        permissions = ProjectPermissions(root, local=local)
        return permissions.undo(granted.changed, granted.retired)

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
