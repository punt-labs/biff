"""Configure observability for a single CLI invocation."""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import typer
from punt_observe.logging import Role

from biff.cli_display import CliDisplay
from biff.git_hooks import HOOKS_DIR_UNRESOLVED_NOTICE
from biff.logging_config import configure_logging
from biff.plugins.claude_code.installer import ClaudeCodeInstaller
from biff.plugins.contract import PluginRegistry
from biff.relay_check import LocalRelayCheck
from biff.repo_toggle import EnablementToggle
from biff.server.state import RepoToggle
from biff.usage import UsageCapture

if TYPE_CHECKING:
    from pathlib import Path

    from biff.enablement import EnablementChange
    from biff.server.status_display import StatusDisplay

_ROLES = {"mcp": Role.MCP, "hook": Role.HOOK}


@dataclass(frozen=True, slots=True)
class McpInvocation:
    """Options, usage pipeline and repo toggle owned by the root CLI context."""

    user: str | None
    usage: UsageCapture
    toggle: RepoToggle
    display: StatusDisplay


@dataclass(frozen=True, slots=True)
class CliInvocation:
    """Options governing CLI observability and interactive output."""

    verbose: bool
    no_telemetry: bool
    user: str | None

    def configure(self, ctx: typer.Context) -> None:
        """Initialize diagnostics and usage capture for this invocation."""
        command = ctx.invoked_subcommand or "repl"
        role = _ROLES.get(command, Role.CLI)
        configure_logging(role, stderr_level="DEBUG" if self.verbose else "WARNING")
        if role is Role.MCP:
            # FastMCP includes raw argument values in its validation logs.
            logging.getLogger("fastmcp.server.server").disabled = True
        self._register_usage(ctx, command, role)

    def _register_usage(self, ctx: typer.Context, command: str, role: Role) -> None:
        if role is not Role.MCP and not UsageCapture.captures_cli_command(command):
            return
        usage = UsageCapture.open(enabled=not self.no_telemetry)
        ctx.call_on_close(usage.telemetry.shutdown)
        if role is Role.MCP:
            ctx.obj = McpInvocation(
                self.user, usage, self.repo_toggle(), CliDisplay.status_display()
            )
        else:
            usage.record_cli_invocation(command)

    @staticmethod
    def plugin_registry() -> PluginRegistry:
        """Register every AI tool's installer.  The one place that names adapters."""
        registry = PluginRegistry()
        registry.register("claude-code", ClaudeCodeInstaller())
        return registry

    @staticmethod
    def repo_toggle() -> RepoToggle:
        """Return the enable/disable toggle the MCP ``biff`` tool runs."""
        return EnablementToggle(CliInvocation.plugin_registry())

    @staticmethod
    def report_enablement(
        root: Path, change: EnablementChange, *, enabling: bool
    ) -> None:
        """Render the effects of a CLI toggle and translate refusal to exit 1."""
        if enabling and not change.git_hooks_resolved:
            typer.echo(HOOKS_DIR_UNRESOLVED_NOTICE)
            raise typer.Exit(code=1)
        CliInvocation.echo_changes(change, enabling=enabling)
        if enabling:
            typer.echo(LocalRelayCheck.enable_note(root), nl=False)
        CliInvocation.echo_incomplete(change)
        if change.failed:
            raise typer.Exit(code=1)

    @staticmethod
    def echo_changes(change: EnablementChange, *, enabling: bool) -> None:
        """Say which CI workflow and git hooks a toggle changed, then its report."""
        removed = "" if enabling else " removed"
        if change.ci_workflow_changed:
            workflow = (
                ".github/workflows/biff-notify.yml" if enabling else "biff-notify.yml"
            )
            typer.echo(f"CI workflow{removed}: {workflow}")
        if change.git_hooks_changed:
            typer.echo(f"Git hooks{removed}: {', '.join(change.git_hooks_changed)}")
        for line in change.enable_report() if enabling else change.disable_report():
            typer.echo(line)

    @staticmethod
    def echo_incomplete(change: EnablementChange) -> None:
        """Say on stderr what a failed run's rollback could not restore."""
        if change.incomplete:
            # The run already failed; a closed stderr must not replace that.
            with contextlib.suppress(OSError, ValueError):
                typer.echo(change.incomplete.summary(), err=True)

    @staticmethod
    def exit_message(exc: BaseException) -> str:
        """Return *exc* and the notes attached to it, one per line."""
        return "\n".join([str(exc), *getattr(exc, "__notes__", ())])

    @staticmethod
    def validate_repl_output(*, json_output: bool, quiet_output: bool) -> None:
        """Reject noninteractive output options when starting the REPL.

        Raises:
            typer.BadParameter: At least one unsupported output option was supplied.
        """
        options = (("--json", json_output), ("--quiet", quiet_output))
        unsupported = [option for option, enabled in options if enabled]
        if unsupported:
            flags = " and ".join(unsupported)
            verb = "is" if len(unsupported) == 1 else "are"
            raise typer.BadParameter(f"{flags} {verb} not supported in REPL mode.")
