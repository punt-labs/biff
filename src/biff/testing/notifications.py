"""Notification tracking for biff MCP integration tests.

Reusable ``MessageHandler`` that counts ``tools/list_changed``
notifications.  Works across all test tiers — integration, NATS E2E, and
subprocess — wherever a ``fastmcp.Client`` accepts a ``message_handler``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from fastmcp.client.messages import MessageHandler

if TYPE_CHECKING:
    from mcp import types as mcp_types


@final
class NotificationTracker(MessageHandler):
    """Message handler that counts ``tools/list_changed`` notifications."""

    _tool_list_changed_count: int

    def __new__(cls) -> Self:
        """Start counting from zero."""
        self = super().__new__(cls)
        self._tool_list_changed_count = 0
        return self

    @property
    def tool_list_changed_count(self) -> int:
        """How many ``tools/list_changed`` notifications have arrived."""
        return self._tool_list_changed_count

    async def on_tool_list_changed(
        self,
        message: mcp_types.ToolListChangedNotification,
    ) -> None:
        """Record a tool-list change notification."""
        del message  # the count is the whole record
        self._tool_list_changed_count += 1
