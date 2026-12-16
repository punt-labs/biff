"""The daemon's talk methods: invite or reply, read what arrived, end."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, final

import biff.daemon.operations.talk as talk_commands
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations._session import update_current_session
from biff.daemon.operations.talk_feed import TalkTransport
from biff.daemon.operations.talk_read import TalkReadout
from biff.wire.command_result import CommandResult
from biff.wire.talk_types import TalkPhase

if TYPE_CHECKING:
    from biff.daemon.domain.params import Params
    from biff.daemon.operations.cli_context import CliContext

__all__ = ["TalkMethods"]

logger = logging.getLogger(__name__)


@final
class TalkMethods:
    """``talk``, ``talk_read`` and ``talk_end``, each run for one session.

    Talk rides NATS core pub/sub, so a relay that does not carry it (the local
    relay) is refused with one message rather than answered with an empty talk.
    """

    GATED: ClassVar[frozenset[str]] = frozenset({"talk"})
    """The calls that wait for the subscription: only ``talk`` needs replies.

    ``talk_read`` returns what is held, which needs no subscription, and says in
    ``ready`` whether new frames are being received; ``talk_end`` resets the local
    state first and publishes best effort.
    """
    READY_SECONDS: ClassVar[float] = 2.0
    """How long a talk call waits for the session's subscription, in seconds.

    It is shorter than the client's request timeout, so a relay that is slow to
    subscribe is answered as ``NOT_READY`` and never as a timeout.
    """

    NOT_READY: ClassVar[CommandResult] = CommandResult(
        text="Talk is not ready yet: the relay has not confirmed this session's "
        "subscription; try again in a moment.",
        error=True,
    )
    NEEDS_NATS: ClassVar[CommandResult] = CommandResult(
        text="Talk requires a NATS relay connection.", error=True
    )

    @staticmethod
    async def talk(ctx: CliContext, p: Params) -> CommandResult:
        """Accept an invite, send a line while connected, or invite.

        With ``line`` set, the call only sends into the live talk with ``to``.
        """
        to, message = p.text("to"), p.text("message", "")
        line = p.flag("line", default=False)
        p.done()
        if not isinstance(ctx.relay, TalkTransport):
            return TalkMethods.reply(ctx, TalkMethods.NEEDS_NATS)
        await update_current_session(ctx)
        done = await talk_commands.talk(ctx, to, message, line=line)
        return TalkMethods.reply(ctx, done)

    @staticmethod
    def reply(ctx: CliContext, done: CommandResult) -> CommandResult:
        """Return *done* as a whole ``talk`` reply, a refusal included.

        A client reads every field of a ``talk`` reply, so each one carries the
        session's standing, its notes and whether it joined the talk.
        """
        return CommandResult(
            text=done.text,
            json_data={
                **TalkReadout.standing_of(ctx.talk).model_dump(),
                "notes": list(done.notes),
                "joined": done.joined,
            },
            error=done.error,
        )

    @staticmethod
    async def talk_read(ctx: CliContext, p: Params) -> CommandResult:
        """Drain the held talk state: invites, lines and a hangup."""
        p.done()
        if not isinstance(ctx.relay, TalkTransport):
            return TalkMethods.NEEDS_NATS
        return (await TalkReadout.take(ctx)).result()

    @staticmethod
    async def talk_end(ctx: CliContext, p: Params) -> CommandResult:
        """Hang up, or withdraw an outstanding invite."""
        p.done()
        was_talking = ctx.talk.phase is not TalkPhase.IDLE
        # The kernel resets the local state before it publishes, so the talk is
        # over whatever the relay does; stamping activity comes after, and an
        # unreachable presence row must not undo that.  The reply, which takes
        # the reports, comes last: a cancelled stamp leaves them for a read.
        ending = await talk_commands.TalkEnding.begin(ctx)
        try:
            await update_current_session(ctx)
        except RELAY_ERRORS:
            logger.info("could not stamp activity after ending a talk", exc_info=True)
        ended = ending.reply(ctx.talk)
        return CommandResult(
            text=ended.text,
            json_data={"ended": was_talking, "notes": list(ended.notes)},
            error=ended.error,
        )
