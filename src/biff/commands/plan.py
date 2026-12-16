"""``biff plan`` — set what you're currently working on."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands.plan_source import PlanWrite

if TYPE_CHECKING:
    from biff.cli_context import CliContext
    from biff.wire.command_result import CommandResult


async def plan(ctx: CliContext, message: str) -> CommandResult:
    """Set the session's plan to *message*, as a person typing it would."""
    return await PlanWrite(ctx, message, "manual").run()
