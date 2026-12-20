"""Run the administrative ``biff`` subcommands: install, enable, doctor, version."""

from __future__ import annotations

import shutil
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import final

import typer

from biff.claude_code.statusline import install, run_statusline, uninstall
from biff.cli.daemon_doctor import DaemonDiagnostics
from biff.cli.enablement_report import EnablementReport
from biff.cli.install import MachineScope
from biff.cli.runtime import CliInvocation
from biff.commands.doctor import installed_plugin_version
from biff.commands.git_hooks import remove_git_hooks
from biff.wire.git_root import find_git_root
from biff.wire.marker_paths import Scope
from biff.wire.supervision.runner import Supervisor

_PLUGIN_ID = "biff@punt-labs"


@final
class AdminCommands:
    """The subcommands that change or inspect the installation, not the team."""

    __slots__ = ()

    @staticmethod
    def version_payload() -> dict[str, str | None]:
        """Return the package and plugin versions for ``--json``."""
        return {
            "version": pkg_version("punt-biff"),
            "plugin_version": installed_plugin_version(),
        }

    @staticmethod
    def version_line() -> str:
        """Return ``biff X`` or ``biff X (plugin Y)`` when a plugin is installed."""
        ver = pkg_version("punt-biff")
        plugin = installed_plugin_version()
        if plugin is None:
            return f"biff {ver}"
        return f"biff {ver} (plugin {plugin})"

    @staticmethod
    def print_version_and_exit(*, value: bool) -> None:
        """Print the version line and exit; the eager ``--version`` callback."""
        if value:
            typer.echo(AdminCommands.version_line())
            raise typer.Exit

    @staticmethod
    def install_statusline() -> None:
        """Install biff into Claude Code's status bar."""
        result = install()
        typer.echo(result.message)
        if not result.installed:
            raise typer.Exit(code=1)

    @staticmethod
    def uninstall_statusline() -> None:
        """Remove biff from Claude Code's status bar."""
        result = uninstall()
        typer.echo(result.message)
        if not result.uninstalled:
            raise typer.Exit(code=1)

    @staticmethod
    def statusline() -> None:
        """Print the status bar text Claude Code displays."""
        typer.echo(run_statusline(), color=True)

    @staticmethod
    def enable(
        start: Path | None,
        scope: Scope,
        *,
        refresh: bool,
        clear_opt_out: bool,
        replace_workflow: bool,
    ) -> None:
        """Enable biff for the project or just this checkout."""
        repo_root = find_git_root(start)
        if repo_root is None:
            raise SystemExit("Not in a git repository. Run this from inside a repo.")
        EnablementReport.enable(
            repo_root,
            scope,
            refresh=refresh,
            clear_opt_out=clear_opt_out,
            replace_workflow=replace_workflow,
        )

    @staticmethod
    def disable(start: Path | None, scope: Scope, *, opt_out: bool) -> None:
        """Disable biff for the project or just this checkout."""
        repo_root = find_git_root(start)
        if repo_root is None:
            raise SystemExit("Not in a git repository. Run this from inside a repo.")
        EnablementReport.disable(repo_root, scope, opt_out=opt_out)

    @staticmethod
    def install_plugin() -> None:
        """Install biff via the punt-labs marketplace (machine scope)."""
        # A failed service install must not strand the plugin: nothing uses biffd yet.
        service_failed = MachineScope.provision()

        claude = shutil.which("claude")
        if not claude:
            # CLI-only install is a SUCCESS, not a partial failure: the biff CLI
            # and MCP server are installed; only the Claude Code plugin is skipped
            # (install-cli-only.md, matching install.sh's --no-plugin path). No
            # "restart Claude Code" line — there's no plugin.
            typer.echo(
                "Installed (CLI-only). Claude Code not found; plugin step skipped."
            )
            raise typer.Exit(code=int(service_failed))

        MachineScope.profile("install")
        code = Supervisor.run_visible(
            claude, "plugin", "install", _PLUGIN_ID, "--scope", "user"
        )
        # Bitwise or: a claude killed by a signal has a negative return code.
        if code | service_failed:
            raise typer.Exit(code=1)
        typer.echo("Installed. Restart Claude Code to activate.")

    @staticmethod
    def uninstall_plugin() -> None:
        """Remove the plugin and this clone's git hooks."""
        plugin_failed = False
        claude = shutil.which("claude")
        if claude:
            uninstall_args = (
                claude,
                "plugin",
                "uninstall",
                _PLUGIN_ID,
                "--scope",
                "user",
            )
            plugin_failed = Supervisor.run_visible(*uninstall_args) != 0
        else:
            typer.echo("claude CLI not found; skipping plugin uninstall.")

        # Per-clone git hooks (deployed by `biff enable --scope project`) are
        # local machinery, so uninstall removes them for this clone. The committed
        # marker/CI workflow are repo policy — left untouched. Project disable
        # removes those as well as this clone's hooks.
        AdminCommands._remove_repo_git_hooks()
        plugin_failed |= MachineScope.deprovision()
        MachineScope.profile("remove")

        if plugin_failed:
            # Surface the plugin failure — but only after the cleanup above ran.
            typer.echo("Warning: a removal step failed (see above).")
            raise typer.Exit(code=1)
        if claude is None:
            # Mirror install's CLI-only messaging: never imply the plugin was
            # removed when there was no `claude` to remove it.
            typer.echo(
                "Uninstalled (CLI-only). Claude Code not found; plugin was not removed."
            )
        else:
            typer.echo("Uninstalled.")

    @staticmethod
    def doctor(user: str | None) -> None:
        """Check biff installation health; exit with the doctor's code if not 0."""
        registry = CliInvocation.plugin_registry(claude=bool(shutil.which("claude")))
        code = DaemonDiagnostics(registry, user).run()
        if code != 0:
            raise typer.Exit(code=code)

    @staticmethod
    def _remove_repo_git_hooks() -> None:
        """Remove biff's git hooks from the current clone; skip outside a repo."""
        repo_root = find_git_root()
        if repo_root is None:
            return
        hooks = remove_git_hooks(repo_root)
        if hooks:
            typer.echo(f"Git hooks removed: {', '.join(hooks)}")
