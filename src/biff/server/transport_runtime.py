"""MCP server construction and private stdio lifecycle diagnostics."""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.server.mcp_assembly import McpAssembly
from biff.wire.config import ResolvedConfig

if TYPE_CHECKING:
    from biff.client.config_files_port import ConfigFiles
    from biff.client.repo_toggle_port import RepoToggle
    from biff.client.status_display import StatusDisplay
    from biff.server.channel_server import ChannelServer
    from biff.server.entrypoints import McpServerOptions
    from biff.server.state import ServerState

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class McpServerBuilder:
    """Bind the launch options to the resolved process configuration."""

    _resolved: ResolvedConfig
    _options: McpServerOptions
    # The user a --user option names; None means biffd names the session.
    _named_user: str | None
    _toggle: RepoToggle
    _config_files: ConfigFiles
    _display: StatusDisplay

    def create_server(self) -> ChannelServer[ServerState]:
        """Create unbound resources with the launch's default caller policy."""
        return McpAssembly(
            self._resolved,
            self._options.user,
            self._named_user,
            self._toggle,
            self._config_files,
            self._display,
        ).server()


@contextmanager
def stdio_lifecycle() -> Generator[None]:
    """Record the stdio server's start and normal stop without paths or payloads.

    Completion is reported only on normal return, not on a crash or exit.
    """
    _logger.info("Starting Biff MCP server (stdio)")
    yield
    _logger.info("stdio MCP shutdown outcome=completed")
