"""``biff status`` — show connection state and session info."""

from __future__ import annotations

from biff.daemon.operations._status_report import StatusReport
from biff.daemon.operations.cli_context import CliContext
from biff.wire.command_result import CommandResult


async def status(ctx: CliContext) -> CommandResult:
    """Show connection state, session info, and pending messages."""
    return await StatusReport(ctx).build()
