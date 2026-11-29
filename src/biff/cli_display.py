"""The status file writer and wall voice a CLI process hands the MCP server."""

from __future__ import annotations

from typing import final

from biff.integration.wall_voice import VoxWallVoice
from biff.plugins.claude_code.unread_file import write_unread_file
from biff.server.status_display import StatusDisplay

__all__ = ["CliDisplay"]


@final
class CliDisplay:
    """Builds the concrete display; the server imports neither of its ports."""

    __slots__ = ()

    @staticmethod
    def status_display() -> StatusDisplay:
        """Return the display that writes the Claude Code status file and speaks."""
        return StatusDisplay(write_unread_file, VoxWallVoice())
