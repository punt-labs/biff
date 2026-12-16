"""``biff status`` — show connection state and session info."""

from __future__ import annotations

from biff.cli_context import CliContext
from biff.commands._status_report import StatusReport
from biff.wire.command_result import CommandResult


async def status(ctx: CliContext) -> CommandResult:
    """Show connection state, session info, and pending messages."""
    return await StatusReport(ctx).build()
