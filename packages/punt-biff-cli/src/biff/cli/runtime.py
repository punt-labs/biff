"""Configure observability for a single CLI invocation."""

from __future__ import annotations

from dataclasses import dataclass

import typer
from punt_observe.logging import Role

from biff.claude_code.registry import plugin_registry
from biff.client.usage import UsageCapture
from biff.harness.contract import PluginRegistry
from biff.wire.logging_config import configure_logging


@dataclass(frozen=True, slots=True)
class CliInvocation:
    """Options governing CLI observability and interactive output."""

    verbose: bool
    no_telemetry: bool

    def configure(self, ctx: typer.Context) -> None:
        """Initialize diagnostics and usage capture for this invocation."""
        command = ctx.invoked_subcommand or "repl"
        role = Role.HOOK if command == "hook" else Role.CLI
        configure_logging(role, stderr_level="DEBUG" if self.verbose else "WARNING")
        if not UsageCapture.captures_cli_command(command):
            return
        usage = UsageCapture.open(enabled=not self.no_telemetry)
        ctx.call_on_close(usage.telemetry.shutdown)
        usage.record_cli_invocation(command)

    @staticmethod
    def plugin_registry(*, claude: bool = True) -> PluginRegistry:
        """Register every AI tool's installer.  The one place that names adapters."""
        registry = plugin_registry()
        if claude:
            return registry
        core = PluginRegistry()
        core.register_deployments(registry.deployments())
        return core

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
