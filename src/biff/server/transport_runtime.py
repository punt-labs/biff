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

_logger = logging.getLogger(__name__)
_EVENTS = {
    "stdio transport returned": "stdio MCP shutdown outcome=completed",
}


@dataclass(frozen=True, slots=True)
class McpServerBuilder:
    """Bind the launch options to the resolved process configuration."""

    _resolved: ResolvedConfig
    _options: McpServerOptions
    _toggle: RepoToggle

    def create_server(self) -> ChannelServer[ServerState]:
        """Create unbound resources with the launch's default caller policy."""
        options = self._options
        overrides = (options.data_dir, options.relay_url)
        return McpAssembly(
            self._resolved, options.user, self._toggle, overrides
        ).server()


class McpLifecycleHandler(logging.Handler):
    """Translate transport events without copying paths or payloads."""

    @classmethod
    @contextmanager
    def stdio(cls) -> Generator[None]:
        """Report completion through the event allowlist only on normal return."""
        _logger.info("Starting Biff MCP server (stdio)")
        yield
        cls().emit(logging.makeLogRecord({"msg": "stdio transport returned"}))

    def emit(self, record: logging.LogRecord) -> None:
        """Translate allowlisted event templates, never their arguments."""
        if isinstance(record.msg, str) and (event := _EVENTS.get(record.msg)):
            _logger.info(event)
