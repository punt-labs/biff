"""Failure boundaries that keep MCP discovery and tool calls apart."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Generator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager

from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR

from biff.models import RelayConnectError

logger = logging.getLogger(__name__)


class RelayLifecycle:
    """Keep relay failures separate from MCP transport availability."""

    @staticmethod
    @contextmanager
    def startup() -> Generator[None]:
        """Allow MCP discovery even when initial session registration fails."""
        try:
            yield
        except (RelayConnectError, TimeoutError, MCPError, ToolError):
            # An MCPError here is attach's report of a registration failure
            # (it names the path of an unusable file); the first tool call
            # attaches again and returns it to the client.
            logger.warning("Relay connection failed during startup")

    @staticmethod
    @asynccontextmanager
    async def tool_call(
        binding: AbstractAsyncContextManager[None],
    ) -> AsyncGenerator[None]:
        """Translate relay attachment failures into safe protocol errors."""
        try:
            async with binding:
                yield
        except (RelayConnectError, TimeoutError):
            raise MCPError(INTERNAL_ERROR, "Relay connection failed") from None
