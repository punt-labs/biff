"""The status file writer and wall voice a CLI process hands the MCP server."""

from __future__ import annotations

from biff.client.status_display import StatusDisplay
from biff.client.unread_file import write_unread_file
from biff.commands.integration import vox
from biff.commands.integration.wall_voice import VoxWallVoice

__all__ = ["status_display"]


def status_display() -> StatusDisplay:
    """Return the display that writes the Claude Code status file and speaks.

    The server imports neither of the display's ports, so the CLI builds it.
    """
    return StatusDisplay(write_unread_file, VoxWallVoice(vox))
