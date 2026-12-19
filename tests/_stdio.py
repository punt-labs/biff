"""Test-only stdio host for exercising the MCP protocol in isolation."""

from __future__ import annotations

import logging
from pathlib import Path

import typer
from punt_observe.logging import Role

from biff.cli.runtime import CliInvocation
from biff.client.mcp_invocation import McpInvocation
from biff.client.usage import UsageCapture
from biff.commands.cli_display import status_display
from biff.commands.repo_toggle import EnablementToggle
from biff.commands.yaml_config_files import YamlConfigFiles
from biff.mcp.entrypoints import McpServerOptions
from biff.wire.logging_config import configure_logging

STDIO_SCRIPT = str(Path(__file__).resolve())
stdio_app = typer.Typer(pretty_exceptions_enable=False)


def repo_toggle() -> EnablementToggle:
    """Use the CLI plugin registry for the test server's enable/disable tool."""
    return EnablementToggle(CliInvocation.plugin_registry())


@stdio_app.command()
def serve(ctx: typer.Context, user: str | None = None) -> None:
    """Start the protocol fixture with a real config, logger and middleware."""
    configure_logging(Role.MCP, stderr_level="WARNING")
    # FastMCP includes raw argument values in its validation logs.
    logging.getLogger("fastmcp.server.server").disabled = True
    usage = UsageCapture.open(enabled=False)
    ctx.call_on_close(usage.telemetry.shutdown)
    ctx.obj = McpInvocation(
        None, usage, repo_toggle(), YamlConfigFiles(), status_display()
    )
    McpServerOptions.mcp(ctx, user)


if __name__ == "__main__":
    stdio_app()
