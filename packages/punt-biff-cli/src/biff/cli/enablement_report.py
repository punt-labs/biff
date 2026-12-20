"""Say on the terminal what ``biff enable`` or ``biff disable`` did."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Self, final

import typer

from biff.cli.runtime import CliInvocation
from biff.commands.enablement import RepoEnablement
from biff.commands.git_hooks import remove_git_hooks
from biff.commands.hooks_notice import HOOKS_DIR_UNRESOLVED_NOTICE
from biff.commands.relay_check import LocalRelayCheck

if TYPE_CHECKING:
    from pathlib import Path

    from biff.commands.enablement import EnablementChange
    from biff.wire.marker_paths import Scope

__all__ = ["EnablementReport"]


@final
class EnablementReport:
    """One enable or disable run, ready to print."""

    __slots__ = ("_change", "_enabling", "_root")

    _root: Path
    _change: EnablementChange
    _enabling: bool

    def __new__(cls, root: Path, change: EnablementChange, *, enabling: bool) -> Self:
        """Create the report of *change*, made in *root*."""
        self = super().__new__(cls)
        self._root = root
        self._change = change
        self._enabling = enabling
        return self

    @staticmethod
    def remove_hooks(root: Path) -> None:
        """Remove the managed hooks for this checkout and report their names."""
        hooks = remove_git_hooks(root)
        if hooks:
            typer.echo(f"Git hooks removed: {', '.join(hooks)}")

    @classmethod
    def enable(
        cls,
        root: Path,
        scope: Scope,
        *,
        refresh: bool,
        clear_opt_out: bool,
        replace_workflow: bool,
    ) -> None:
        """Enable biff in *root* and print what changed.

        Raises:
            SystemExit: enabling was refused or failed.
        """
        try:
            change = RepoEnablement(
                root, CliInvocation.plugin_registry(), scope
            ).enable(
                refresh=refresh,
                clear_opt_out=clear_opt_out,
                replace_workflow=replace_workflow,
            )
        except (OSError, ValueError) as exc:
            raise SystemExit(CliInvocation.exit_message(exc)) from None
        cls(root, change, enabling=True).echo()

    @classmethod
    def disable(cls, root: Path, scope: Scope, *, opt_out: bool) -> None:
        """Disable biff in *root* and print what changed.

        Raises:
            SystemExit: disabling was refused or failed.
        """
        try:
            change = RepoEnablement(
                root, CliInvocation.plugin_registry(), scope
            ).disable(opt_out=opt_out)
        except (OSError, ValueError) as exc:
            raise SystemExit(CliInvocation.exit_message(exc)) from None
        cls(root, change, enabling=False).echo()

    def echo(self) -> None:
        """Render the effects and translate a refusal to exit 1."""
        if self._enabling and not self._change.git_hooks_resolved:
            typer.echo(HOOKS_DIR_UNRESOLVED_NOTICE)
            raise typer.Exit(code=1)
        self._echo_changes()
        if self._enabling:
            typer.echo(LocalRelayCheck.enable_note(self._root), nl=False)
        self._echo_incomplete()
        if self._change.failed:
            raise typer.Exit(code=1)

    def _echo_changes(self) -> None:
        """Say which CI workflow and git hooks the toggle changed, then its report."""
        change = self._change
        removed = "" if self._enabling else " removed"
        if change.ci_workflow_changed:
            workflow = (
                ".github/workflows/biff-notify.yml"
                if self._enabling
                else "biff-notify.yml"
            )
            typer.echo(f"CI workflow{removed}: {workflow}")
        if change.git_hooks_changed:
            typer.echo(f"Git hooks{removed}: {', '.join(change.git_hooks_changed)}")
        lines = change.enable_report() if self._enabling else change.disable_report()
        for line in lines:
            typer.echo(line)

    def _echo_incomplete(self) -> None:
        """Say on stderr what a failed run's rollback could not restore."""
        if self._change.incomplete:
            # The run already failed; a closed stderr must not replace that.
            with contextlib.suppress(OSError, ValueError):
                typer.echo(self._change.incomplete.summary(), err=True)
