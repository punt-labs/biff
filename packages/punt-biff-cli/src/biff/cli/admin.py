"""Run the administrative ``biff`` subcommands: install, enable, doctor, version."""

from __future__ import annotations

import subprocess
from contextlib import ExitStack, chdir
from dataclasses import dataclass, replace
from importlib.metadata import version as pkg_version
from pathlib import Path
from typing import TYPE_CHECKING, final

import typer

from biff.claude_code.statusline import install, run_statusline, uninstall
from biff.cli.bridge_policy import BridgePlan
from biff.cli.daemon_doctor import DaemonDiagnostics
from biff.cli.enablement_report import EnablementReport
from biff.cli.harness_install import HarnessInstall
from biff.cli.install import Host, InstallPlan, MachineScope
from biff.cli.install_updates import InstallConsent, InstallUpdates
from biff.cli.runtime import CliInvocation
from biff.commands.doctor import installed_plugin_version
from biff.wire.git_root import find_git_root

if TYPE_CHECKING:
    from biff.wire.marker_paths import Scope


@dataclass(frozen=True, slots=True)
class _BiffInstall:
    """Apply a validated host selection at machine scope only."""

    plan: InstallPlan
    saved: Path
    devin_scope: str = "local"

    @classmethod
    def select(cls, plugins: str | None, devin_scope: str = "local") -> _BiffInstall:
        """Resolve the request before creating files or starting the daemon."""
        saved = MachineScope.preferences()
        plan = InstallPlan.select(plugins, saved)
        if devin_scope != "local":
            cls._check_scope(plan, devin_scope)
        return cls(plan, saved, devin_scope)

    @staticmethod
    def _check_scope(plan: InstallPlan, scope: str) -> None:
        if not all((plan.explicit, "devin" in plan.executables())):
            raise ValueError("Select devin explicitly to set its scope")
        if scope != "cloud":
            raise ValueError("Expected local or cloud for --devin-scope")
        if not BridgePlan.resolve(("devin",)).devin_cloud:
            raise RuntimeError("Devin cloud installation blocked by release policy")

    def _native(self, *, recorded: bool = False) -> HarnessInstall:
        paths = self.plan.executables()
        for host in self.plan.hosts:
            if host.external:
                paths.pop(host.name)
        return HarnessInstall(
            tuple(paths),
            executables=paths,
            version=pkg_version("punt-biff"),
            claude_version=pkg_version("punt-biff-claude-code"),
            devin_scope=None if recorded else self.devin_scope,
        )

    @classmethod
    def verify_recorded(
        cls, excluded: set[str], *, verbose: bool
    ) -> tuple[bool, tuple[str, ...]]:
        """Check each receipt independently, keeping installer verification strict."""
        folder = MachineScope.preferences().parent / "plugins"
        names = InstallPlan.recorded(folder)
        checks: tuple[str, ...] = ()
        if names:
            selected = cls.select(",".join(sorted(names)))
            if verbose:
                selected.plan.output().show("verify managed plugins")
            checks = selected._check_recorded()
        return "claude" in names or cls._legacy_checks(excluded), checks

    def _check_recorded(self) -> tuple[str, ...]:
        verified: list[Host] = []
        failures: list[str] = []
        for host in self.plan.hosts:
            if host.reason == "skipped":
                continue
            try:
                self._check_host(host)
            except (OSError, ValueError, RuntimeError) as exc:
                detail = str(exc).removeprefix(host.name + ": ")
                failures.append(f"{host.name}: {detail}")
            else:
                verified.append(host)
        InstallPlan(tuple(verified), explicit=True).output().managed()
        return tuple(failures)

    def _check_host(self, host: Host) -> None:
        if host.reason:
            raise RuntimeError(f"{host.reason}; check {host.name} --version and PATH")
        one = replace(self, plan=InstallPlan((host,), explicit=True))
        cloud = one._verify(one._native(recorded=True), managed=True)
        one.plan.output().devin_delivery(cloud=cloud)
        if host.name == "opencode":
            typer.echo(
                "  OpenCode: registration verified; agent tools, binding, status "
                "freshness and wake unverified. Check /biff/status in this session."
            )

    @staticmethod
    def _legacy_checks(excluded: set[str]) -> bool:
        return "claude" not in excluded and not Host.detect("claude").reason

    def _verify(self, native: HarnessInstall, *, managed: bool = False) -> bool:
        cloud = native.verify(managed=managed)
        for host in self.plan.hosts:
            if host.external:
                self._updates(dry_run=True).verify_external(host)
        self._verify_profiles()
        return cloud

    def _verify_profiles(self) -> None:
        bridges = BridgePlan.resolve(tuple(self.plan.executables())).bridges
        if "devin" in bridges:
            MachineScope.profile("check-devin")
        if set(bridges) - {"devin"}:
            MachineScope.profile("check")

    def _manager(self, host: Host) -> HarnessInstall:
        return replace(self, plan=InstallPlan((host,), explicit=False))._native()

    def _updates(self, *, dry_run: bool, interactive: bool = False) -> InstallUpdates:
        return InstallUpdates(self._manager, InstallConsent(interactive), dry_run)

    def apply(self, *, dry_run: bool, interactive: bool = False) -> None:
        """Check selection and offer native updates before provisioning Biff."""
        updates = self._updates(dry_run=dry_run, interactive=interactive)
        selected = replace(self, plan=updates.resolve(self.plan))
        selected._apply(dry_run=dry_run)

    def _apply(self, *, dry_run: bool) -> None:
        self._preview(self.plan.output().heading(dry_run=dry_run))
        if dry_run:
            typer.echo("No changes made. Omit --dry-run to apply.")
            return
        native = self._native()
        bridges = BridgePlan.resolve(tuple(self.plan.executables()))
        if bridges.bridges:
            MachineScope.ensure_proxy()
            self._check_profiles(bridges)
        self._install(native, bridges)

    def _check_profiles(self, bridges: BridgePlan) -> None:
        """Recheck after external commands that can also write proxy profiles."""
        for host in self.plan.hosts:
            if host.name in bridges.bridges and (
                error := MachineScope.proxy_check(host)
            ):
                raise RuntimeError(f"{host.name}: {error}")

    def _install(self, native: HarnessInstall, bridges: BridgePlan) -> None:
        claude = "claude" in self.plan.executables()
        with ExitStack() as undo:
            failed = MachineScope.provision(undo)
            record = MachineScope.prepare(self.plan, undo, bridges=bridges.bridges)
            undo.callback(native.rollback)
            undo.callback(
                typer.echo, "Installation failed; starting rollback.", err=True
            )
            self._verify_routing(bridges)
            native.install()
            self._verify(native)
            # Install checks the machine. Running doctor in the caller's checkout
            # would write a relay probe there, even without repository activation.
            with chdir(Path.home().anchor), self.plan.output().diagnostics():
                AdminCommands.diagnose(None, claude=claude)
            self._finish(failed=failed)
            record.commit()
            undo.pop_all()
        self.plan.output().complete()

    @staticmethod
    def _verify_routing(bridges: BridgePlan) -> None:
        if not bridges.bridges:
            return
        try:
            bridges.verify()
        except ValueError as exc:
            raise RuntimeError(str(exc)) from exc
        typer.echo(f"Verified bridges: {','.join(sorted(bridges.bridges))}")

    def _finish(self, *, failed: bool) -> None:
        if not self.plan.executables():
            typer.echo("Installed (CLI-only).")
        if failed:
            raise typer.Exit(code=1)

    def _preview(self, action: str) -> None:
        self.plan.output().show(action)
        if self.plan.unavailable():
            raise RuntimeError("Requested plugin host unavailable")

    def remove(self, *, selective: bool) -> None:
        """Remove only receipted resources and remember deliberate opt-outs."""
        self._preview("remove owned plugins")
        if not self.plan.executables():
            return
        preferences = self.plan.after_removal(self.saved)
        native = self._native(recorded=True)
        with ExitStack() as undo:
            undo.callback(native.rollback)
            native.remove()
            if selective:
                self.saved.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                MachineScope.write(self.saved, preferences)
            undo.pop_all()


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
    def recover_install() -> None:
        """Restore interrupted writes without selecting or provisioning hosts."""
        try:
            if Path.home().exists():
                with MachineScope.transaction():
                    return
        except (OSError, RuntimeError) as exc:
            typer.echo(f"Biff install: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    @staticmethod
    def install_plugin(
        plugins: str | None,
        *,
        dry_run: bool,
        devin_scope: str = "local",
        interactive: bool = False,
    ) -> None:
        """Install Biff for the selected local hosts."""
        try:
            if dry_run:
                _BiffInstall.select(plugins, devin_scope).apply(
                    dry_run=True, interactive=interactive
                )
                return
            with MachineScope.transaction():
                _BiffInstall.select(plugins, devin_scope).apply(
                    dry_run=False, interactive=interactive
                )
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            typer.echo(f"Biff install: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    @staticmethod
    def uninstall_plugin(plugins: str | None) -> None:
        """Remove selected plugins or all resources, including legacy installs."""
        try:
            with MachineScope.transaction():
                AdminCommands._uninstall(plugins)
        except ValueError as exc:
            raise typer.BadParameter(str(exc)) from exc
        except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
            typer.echo(f"Biff uninstall: {exc}", err=True)
            raise typer.Exit(code=1) from exc

    @staticmethod
    def _uninstall(plugins: str | None) -> None:
        if plugins is not None:
            _BiffInstall.select(plugins).remove(selective=True)
            return
        saved = MachineScope.preferences()
        recorded = InstallPlan.recorded(saved.parent / "plugins")
        failed = [AdminCommands._remove_owned(name) for name in sorted(recorded)]
        AdminCommands._full_cleanup(saved, recorded, failed=any(failed))

    @staticmethod
    def _remove_owned(name: str) -> bool:
        try:
            _BiffInstall.select(name).remove(selective=False)
        except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
            typer.echo(
                f"{name}: {exc}; restore the host and retry biff uninstall", err=True
            )
            return True
        return False

    @staticmethod
    def _legacy(saved: Path, recorded: set[str]) -> bool:
        if "claude" in recorded:
            return False
        if not recorded and not saved.exists():
            return True
        return MachineScope.has_legacy_plugin(installed_plugin_version())

    @staticmethod
    def _full_cleanup(saved: Path, recorded: set[str], *, failed: bool) -> None:
        claude = Host.detect("claude")
        legacy_failed = AdminCommands._legacy(
            saved, recorded
        ) and AdminCommands._remove_plugin(claude)
        if failed:
            msg = (
                "Kept biffd and the proxy profile for retained plugins. "
                "Resolve the host errors above and retry biff uninstall."
            )
            raise RuntimeError(msg)
        AdminCommands._finish_cleanup(claude, plugin_failed=legacy_failed)
        saved.unlink(missing_ok=True)

    @staticmethod
    def _finish_cleanup(claude: Host, *, plugin_failed: bool) -> None:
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
        if claude.reason == "missing":
            # Mirror install's CLI-only messaging: never imply the plugin was
            # removed when there was no `claude` to remove it.
            typer.echo(
                "Uninstalled (CLI-only). Claude Code not found; plugin was not removed."
            )
        else:
            typer.echo("Uninstalled.")

    @staticmethod
    def _remove_plugin(claude: Host) -> bool:
        if claude.reason == "missing":
            typer.echo("claude CLI not found; skipping plugin uninstall.")
            return False
        if claude.reason:
            typer.echo(f"claude: {claude.reason}; refusing legacy removal.", err=True)
            return True
        return HarnessInstall.remove_legacy_claude(claude.executable)

    @staticmethod
    def doctor(user: str | None, *, verbose: bool = False) -> None:
        """Check biff installation health; exit with the doctor's code if not 0."""
        if not verbose:
            typer.echo(f"Biff {pkg_version('punt-biff-cli')} · Health check")
        try:
            excluded = InstallPlan.excluded(MachineScope.preferences())
            claude, checks = _BiffInstall.verify_recorded(excluded, verbose=verbose)
        except (OSError, ValueError, RuntimeError) as exc:
            claude = False
            checks = (str(exc),)
        AdminCommands.diagnose(user, claude=claude, verbose=verbose, checks=checks)

    @staticmethod
    def diagnose(
        user: str | None,
        *,
        claude: bool,
        verbose: bool = True,
        checks: tuple[str, ...] = (),
    ) -> None:
        """Keep the detailed report available to the installer and verbose mode."""
        registry = CliInvocation.plugin_registry(claude=claude)
        diagnostics = DaemonDiagnostics(registry, user, checks)
        code = diagnostics.run() if verbose else diagnostics.summary()
        if code != 0:
            raise typer.Exit(code=code)

    @staticmethod
    def _remove_repo_git_hooks() -> None:
        """Remove biff's git hooks from the current clone; skip outside a repo."""
        repo_root = find_git_root()
        if repo_root is None:
            return
        EnablementReport.remove_hooks(repo_root)
