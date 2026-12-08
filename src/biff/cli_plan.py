"""Set a session's plan, with what only the calling process can do."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff import commands
from biff._stdlib import expand_bead_id
from biff.plan_marker import PlanMarker

if TYPE_CHECKING:
    from biff.cli_context import CliContext
    from biff.commands import CommandResult

__all__ = ["CallerPlan"]


@final
class CallerPlan:
    """The plan command as the process that ran it performs it."""

    @staticmethod
    async def set(ctx: CliContext, message: str) -> CommandResult:
        """Set the plan to *message* (empty clears it) and sync the plan-gate marker.

        The marker keys on the harness session the edit-gate hook reads.  A CLI
        client keys its own marker on its stored session (``DaemonCli.plan``).
        """
        message = expand_bead_id(message)
        result = await commands.plan(ctx, message)
        if not result.error:
            PlanMarker.sync(message, PlanMarker.declared_session())
        return result
