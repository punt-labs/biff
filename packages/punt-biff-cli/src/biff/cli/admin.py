"""Run the administrative ``biff`` subcommands: install, enable, doctor, version."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import final

import typer

from biff.claude_code.statusline import install, run_statusline, uninstall
from biff.cli.daemon_doctor import DaemonDiagnostics
from biff.cli.enablement_report import EnablementReport
from biff.cli.install import Host, InstallPlan, MachineScope, PluginAdapter
from biff.cli.runtime import CliInvocation
from biff.commands.doctor import installed_plugin_version
from biff.commands.git_hooks import remove_git_hooks
from biff.wire.git_root import find_git_root
from biff.wire.marker_paths import Scope
from biff.wire.supervision.runner import Supervisor

_PLUGIN_ID = "biff@punt-labs"


@dataclass(frozen=True, slots=True)
class _BiffInstall:
    """Apply a validated host selection at machine scope only."""

    plan: InstallPlan
    saved: Path

    @staticmethod
    def claude(host: Host, stdin: str | None) -> None:
        """Install the proxy profile and Claude Code's user plugin."""
        MachineScope.profile("install")
        if host.run("plugin", "install", _PLUGIN_ID, "--scope", "user", stdin=stdin):
            typer.echo(
                "Claude plugin failed; retry biff install --plugins claude.",
                err=True,
            )
            raise typer.Exit(code=1)
        typer.echo("Installed. Restart Claude Code to activate.")

    def apply(self, *, dry_run: bool, stdin: str | None) -> None:
        """Show the plan and reject unmet requirements before provisioning."""
        if self._preview():
            typer.echo(
                "Cannot apply plan. Resolve the reported issues or select a subset.",
                err=True,
            )
            raise typer.Exit(code=1)
        if dry_run:
            return
        failed = MachineScope.provision()
        self._plugins(stdin)
        self._finish(failed=failed)

    def _plugins(self, stdin: str | None) -> None:
        for host in self.plan.selected():
            self.plan.adapters[host.name].install(host, stdin)
        if not self.plan.selected():
            typer.echo("Installed (CLI-only).")

    def _finish(self, *, failed: bool) -> None:
        if failed:
            raise typer.Exit(code=1)
        preferences = self.plan.preferences()
        if preferences is not None:
            MachineScope.write(self.saved, preferences)

    def _preview(self) -> bool:
        names = ",".join(h.name for h in self.plan.selected())
        typer.echo(
            "Plan: provision Biff home and biffd service.\n"
            f"Selected plugins: {names or 'none'}"
        )
        return self._check_hosts()

    def _check_hosts(self) -> bool:
        refusals = [self._refused(host) for host in self.plan.hosts]
        return any(refusals)

    def _refused(self, host: Host) -> bool:
        action, refused = self.plan.assess(host)
        typer.echo(f"{host.name}: {action} {host.version}".rstrip())
        return refused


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
    def install_plugin(
        plugins: str | None, *, dry_run: bool, stdin: str | None
    ) -> None:
        """Install Biff for the selected local hosts."""
        saved = MachineScope.preferences()
        try:
            plan = InstallPlan.select(plugins, AdminCommands.plugin_adapters(), saved)
            _BiffInstall(plan, saved).apply(dry_run=dry_run, stdin=stdin)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        except (OSError, subprocess.TimeoutExpired) as exc:
            typer.echo(f"Biff install: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    @staticmethod
    def plugin_adapters() -> dict[str, PluginAdapter]:
        """Return the native installers available to the machine install command."""
        return {
            "claude": PluginAdapter(
                "install proxy profile and marketplace plugin (user)",
                MachineScope.proxy_check,
                _BiffInstall.claude,
            )
        }

    @staticmethod
    def uninstall_plugin() -> None:
        """Remove the plugin and this clone's git hooks."""
        claude = shutil.which("claude")
        plugin_failed = AdminCommands._remove_plugin(claude)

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
    def _remove_plugin(claude: str | None) -> bool:
        if not claude:
            typer.echo("claude CLI not found; skipping plugin uninstall.")
            return False
        args = (claude, "plugin", "uninstall", _PLUGIN_ID, "--scope", "user")
        return Supervisor.run_visible(*args) != 0

    @staticmethod
    def doctor(user: str | None) -> None:
        """Check biff installation health; exit with the doctor's code if not 0."""
        try:
            excluded = InstallPlan.excluded(MachineScope.preferences())
        except (OSError, ValueError) as exc:
            typer.echo(f"Cannot read plugin exclusions: {exc}", err=True)
            raise typer.Exit(code=1) from exc
        claude = "claude" not in excluded and bool(Host.find("claude"))
        AdminCommands.diagnose(user, claude=claude)

    @staticmethod
    def diagnose(user: str | None, *, claude: bool) -> None:
        """Run doctor against the current selection before saving exclusions."""
        registry = CliInvocation.plugin_registry(claude=claude)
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
