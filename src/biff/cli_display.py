"""The status file writer and wall voice a CLI process hands the MCP server."""

from __future__ import annotations

from biff.integration.wall_voice import VoxWallVoice
from biff.plugins.claude_code.unread_file import write_unread_file
from biff.server.status_display import StatusDisplay

__all__ = ["status_display"]


def status_display() -> StatusDisplay:
    """Return the display that writes the Claude Code status file and speaks.

    The server imports neither of the display's ports, so the CLI builds it.
    """
    return StatusDisplay(write_unread_file, VoxWallVoice())
