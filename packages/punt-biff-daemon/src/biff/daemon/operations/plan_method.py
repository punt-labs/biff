"""The daemon's ``plan`` method: set the session's plan as a person or a hook."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.daemon.domain.refusal import RefusalError
from biff.daemon.operations.plan_source import PLAN_SOURCES, PlanWrite
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    from biff.daemon.domain.params import Params
    from biff.daemon.operations.cli_context import CliContext
    from biff.wire.command_result import CommandResult

__all__ = ["PlanMethod"]


@final
class PlanMethod:
    """``plan``: ``message`` and an optional ``source``, ``manual`` or ``auto``."""

    __slots__ = ()

    @staticmethod
    async def plan(ctx: CliContext, p: Params) -> CommandResult:
        """Set the plan; an absent ``source`` is ``manual``.

        Raises:
            RefusalError: ``source`` is neither ``manual`` nor ``auto``.
        """
        message = p.text("message")
        source = p.text("source", "manual")
        p.done()
        for known in PLAN_SOURCES:
            if source == known:
                return await PlanWrite(ctx, message, known).run()
        msg = f"plan: source must be one of {', '.join(PLAN_SOURCES)}"
        raise RefusalError.of(ErrorCode.INVALID_PARAMS, msg)
