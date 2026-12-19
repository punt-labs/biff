"""Enable or disable biff in a repo and render the report the MCP tool returns."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.commands.enablement import RepoEnablement
from biff.commands.hooks_notice import HOOKS_DIR_UNRESOLVED_NOTICE
from biff.wire.marker_paths import Scope

if TYPE_CHECKING:
    from pathlib import Path

    from biff.harness.contract import PluginRegistry

__all__ = ["EnablementToggle"]


@final
class EnablementToggle:
    """Run :class:`~biff.commands.enablement.RepoEnablement`; return its report."""

    __slots__ = ("_plugins",)

    _plugins: PluginRegistry

    def __new__(cls, plugins: PluginRegistry) -> Self:
        """Create a toggle that runs each registered tool's installer."""
        self = super().__new__(cls)
        self._plugins = plugins
        return self

    def enable(
        self,
        root: Path,
        *,
        scope: Scope = Scope.LOCAL,
        refresh: bool = False,
        clear_opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> str:
        """Enable biff in *root*; the notice when no hooks directory resolves."""
        try:
            change = RepoEnablement(root, self._plugins, scope).enable(
                refresh=refresh,
                clear_opt_out=clear_opt_out,
                replace_workflow=replace_workflow,
            )
        except (OSError, ValueError) as exc:
            notes = getattr(exc, "__notes__", ())
            if not notes:
                raise
            # A rollback that could not finish is part of the answer, not a log line.
            return "\n".join([f"Error: {exc}", *notes])
        if not change.git_hooks_resolved:
            # Fail loud, identical to the CLI `biff enable` surface: enable
            # wrote nothing (marker included), so never claim success.
            return HOOKS_DIR_UNRESOLVED_NOTICE
        return "\n".join(change.tell_incomplete(change.enable_report()))

    def disable(
        self, root: Path, *, scope: Scope = Scope.LOCAL, opt_out: bool = False
    ) -> str:
        """Disable biff in *root* and return the report."""
        change = RepoEnablement(root, self._plugins, scope).disable(opt_out=opt_out)
        return "\n".join(change.tell_incomplete(change.disable_report()))

    def status(self, root: Path) -> str:
        """Describe whether biff is on in *root* and which marker decided it."""
        return self._plugins.deployments().activation_status(root)
