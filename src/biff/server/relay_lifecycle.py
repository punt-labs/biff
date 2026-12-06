"""Failure boundaries that keep MCP discovery and tool calls apart."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Generator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager

from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR

logger = logging.getLogger(__name__)


class RelayLifecycle:
    """Keep failures to ask biffd separate from MCP transport availability."""

    @staticmethod
    @contextmanager
    def startup() -> Generator[None]:
        """Allow MCP discovery even when biffd cannot be asked at startup."""
        try:
            yield
        except (TimeoutError, MCPError, ToolError) as exc:
            # The first tool call asks biffd again and returns the failure to
            # the client.  A ToolError's words can name another user, so only
            # its type is said here; biffd's refusal is logged once, by cause,
            # where it is raised.
            logger.warning(
                "Asking biffd failed during startup (%s); the first tool call asks "
                "again",
                type(exc).__name__,
            )

    @staticmethod
    @asynccontextmanager
    async def tool_call(
        binding: AbstractAsyncContextManager[None],
    ) -> AsyncGenerator[None]:
        """Translate a timeout asking biffd into a safe protocol error."""
        try:
            async with binding:
                yield
        except TimeoutError as exc:
            msg = "Asking biffd timed out"
            raise MCPError(INTERNAL_ERROR, msg) from exc
