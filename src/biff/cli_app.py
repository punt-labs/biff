"""The root ``biff`` Typer app with its command groups attached."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.app.app import DaemonApps
from biff.plugins.claude_code._hook_cli import HookAwareCli
from biff.server.entrypoints import McpServerOptions

if TYPE_CHECKING:
    import typer

__all__ = ["build_app"]


def build_app() -> typer.Typer:
    """Return the root app with the ``mcp`` command and ``daemon`` group.

    This is the one place that names the attached groups.
    """
    app = HookAwareCli.create_app()
    app.command()(McpServerOptions.mcp)
    app.add_typer(DaemonApps.group(), name="daemon")
    return app
