"""Failure boundaries that keep MCP discovery and tool calls apart."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator, Generator
from contextlib import AbstractAsyncContextManager, asynccontextmanager, contextmanager

from fastmcp.exceptions import ToolError

from biff.mcp.marker_error import UnreadableMarkerError
from biff.wire.unloggable import UnloggableError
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
        except (TimeoutError, ToolError) as exc:
            RelayLifecycle._log_startup_failure(exc)

    @staticmethod
    def _log_startup_failure(exc: TimeoutError | ToolError) -> None:
        if isinstance(exc, UnreadableMarkerError):
            # A local permission problem: biffd was never asked.
            # loggable, because a refusal can be what was unwinding when it was
            # raised, and its words would ride along.
            logger.warning(
                "%s; the first tool call says so again", UnloggableError.loggable(exc)
            )
            return
        # The first tool call asks biffd again and returns the failure to the
        # client.  biffd's words can name another user, so a refusal is said by
        # its code; every other failure is said in full, with its traceback,
        # because biffd's log holds nothing of it.
        logger.warning(
            "Asking biffd failed during startup (%s); the first tool call asks again",
            UnloggableError.loggable(exc),
            exc_info=UnloggableError.traceable(exc),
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
            # biffd's own timeouts arrive as ToolError, so this is the call itself.
            logger.warning(
                "the tool call timed out: %s",
                UnloggableError.loggable(exc),
                exc_info=UnloggableError.traceable(exc),
            )
            msg = "The tool call timed out"
            raise MCPError(INTERNAL_ERROR, msg) from exc
