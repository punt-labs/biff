"""Configure observability for a single CLI invocation."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

import typer
from punt_observe.logging import Role

from biff.claude_code.installer import ClaudeCodeInstaller
from biff.client.mcp_invocation import McpInvocation
from biff.client.usage import UsageCapture
from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.commands.cli_display import status_display
from biff.commands.repo_toggle import EnablementToggle
from biff.commands.yaml_config_files import YamlConfigFiles
from biff.harness.contract import PluginRegistry
from biff.wire.logging_config import configure_logging

if TYPE_CHECKING:
    from biff.client.repo_toggle_port import RepoToggle

_ROLES = {"mcp": Role.MCP, "hook": Role.HOOK}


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
                self.user,
                usage,
                self.repo_toggle(),
                YamlConfigFiles(),
                status_display(),
            )
        else:
            usage.record_cli_invocation(command)

    @staticmethod
    def plugin_registry() -> PluginRegistry:
        """Register every AI tool's installer.  The one place that names adapters."""
        registry = PluginRegistry()
        registry.register("claude-code", ClaudeCodeInstaller())
        registry.register_deployments(GitCheckoutDeployments())
        return registry

    @staticmethod
    def repo_toggle() -> RepoToggle:
        """Return the enable/disable toggle the MCP ``biff`` tool runs."""
        return EnablementToggle(CliInvocation.plugin_registry())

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
