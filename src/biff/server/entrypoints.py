"""The ``biff mcp`` command: options and server construction."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated

import typer

from biff.client.mcp_invocation import McpInvocation
from biff.client.usage import McpUsageMiddleware
from biff.server.channel import take_channel_mode
from biff.server.transport_runtime import McpServerBuilder, stdio_lifecycle
from biff.wire.config import load_mcp_config

if TYPE_CHECKING:
    from biff.client.config_files_port import ConfigFiles
    from biff.client.repo_toggle_port import RepoToggle
    from biff.client.status_display import StatusDisplay
    from biff.server.channel_server import ChannelServer
    from biff.server.state import ServerState

_User = Annotated[
    str | None, typer.Option(help="Your username. Auto-detected from GitHub CLI.")
]


@dataclass(frozen=True, slots=True)
class McpServerOptions:
    """The options of ``biff mcp`` and the server they construct."""

    user: str | None

    def create_server(
        self,
        toggle: RepoToggle,
        config_files: ConfigFiles,
        display: StatusDisplay,
        *,
        default_user: str | None = None,
    ) -> ChannelServer[ServerState]:
        """Resolve configuration and build an unbound MCP server."""
        # `biff --user X mcp` and `biff mcp --user X` both name the user biffd is
        # told; only the second, the launch's own, also lets unstamped calls in.
        named = self.user or default_user
        resolved = load_mcp_config(user_override=named)

        return McpServerBuilder(
            resolved, self, named, toggle, config_files, display
        ).create_server()

    def _observed_server(self, ctx: typer.Context) -> ChannelServer[ServerState]:
        invocation = ctx.find_object(McpInvocation)
        if invocation is None:
            msg = "the root CLI callback did not register an MCP invocation"
            raise RuntimeError(msg)
        server = self.create_server(
            invocation.toggle,
            invocation.config_files,
            invocation.display,
            default_user=invocation.user,
        )
        server.add_middleware(McpUsageMiddleware(invocation.usage))
        return server

    @classmethod
    def mcp(
        cls,
        ctx: typer.Context,
        user: _User = None,
    ) -> None:
        """Start the biff MCP server (stdio transport)."""
        # First, so the git subprocesses of the config load never inherit it.
        on = take_channel_mode()
        with stdio_lifecycle():
            cls(user)._observed_server(ctx).run_stdio(channel=on)
