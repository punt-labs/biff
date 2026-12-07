"""MCP server construction and private stdio lifecycle diagnostics."""

from __future__ import annotations

import logging
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.config import ResolvedConfig
from biff.server.mcp_assembly import McpAssembly

if TYPE_CHECKING:
    from biff.server.channel_server import ChannelServer
    from biff.server.entrypoints import McpServerOptions
    from biff.server.state import RepoToggle, ServerState
    from biff.server.status_display import StatusDisplay

_logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class McpServerBuilder:
    """Bind the launch options to the resolved process configuration."""

    _resolved: ResolvedConfig
    _options: McpServerOptions
    # The user a --user option names; None means biffd names the session.
    _named_user: str | None
    _toggle: RepoToggle
    _display: StatusDisplay

    def create_server(self) -> ChannelServer[ServerState]:
        """Create unbound resources with the launch's default caller policy."""
        return McpAssembly(
            self._resolved,
            self._options.user,
            self._named_user,
            self._toggle,
            self._display,
        ).server()


class McpLifecycle:
    """Record the stdio server's start and normal stop without paths or payloads."""

    @staticmethod
    @contextmanager
    def stdio() -> Generator[None]:
        """Report completion only on normal return, not on a crash or exit."""
        _logger.info("Starting Biff MCP server (stdio)")
        yield
        _logger.info("stdio MCP shutdown outcome=completed")
