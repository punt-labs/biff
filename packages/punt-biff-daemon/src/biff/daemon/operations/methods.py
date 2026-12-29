"""The daemon's methods: one per command object, each returning wire data."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, cast, final

from pydantic import JsonValue, TypeAdapter
from pydantic_core import to_jsonable_python

import biff.daemon.operations.commands as commands
from biff.daemon.domain.params import Params
from biff.daemon.domain.refusal import RefusalError
from biff.daemon.operations.activity_count import count_activity
from biff.daemon.operations.channel_check_methods import ChannelCheckMethods
from biff.daemon.operations.plan_method import PlanMethod
from biff.daemon.operations.read_method import Outcome, ReadMethod
from biff.daemon.operations.session_methods import SessionMethods
from biff.daemon.operations.talk_methods import TalkMethods
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.cli_context import CliContext
    from biff.daemon.operations.session_verbs import IdentityLookup
    from biff.daemon.operations.sessions import SessionTable
    from biff.wire.command_result import CommandResult
    from biff.wire.session_store_port import SessionStore

__all__ = ["Methods"]

_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)

type Handler = Callable[[CliContext, Params], Awaitable[CommandResult]]


@final
class Methods:
    """Dispatches a method name to its command object."""

    __slots__ = ("_annotate_status", "_read", "_sessions", "_table", "_talk_read")

    _table: dict[str, Handler]
    _sessions: SessionMethods
    _talk_read: ReadMethod.Talk
    _read: ReadMethod
    _annotate_status: Callable[[CommandResult], CommandResult]

    def __new__(
        cls,
        records: SessionStore,
        live: SessionTable,
        read_budget: int | None = None,
        *,
        annotate_status: Callable[[CommandResult], CommandResult],
        lookup: IdentityLookup | None = None,
    ) -> Self:
        """Create the table of every served method.

        *records* and *live* serve the ``session_*`` methods.  *read_budget* is the most
        mail, in bytes of JSON, one ``read`` reply carries; the rest stays
        unread for the next ``read``.
        """
        self = super().__new__(cls)
        self._sessions = SessionMethods(records, live, lookup)
        self._read = ReadMethod(read_budget)
        self._talk_read = ReadMethod.Talk(Methods._read_talk)
        self._annotate_status = annotate_status
        self._table = {
            "who": Methods._who,
            "finger": Methods._finger,
            "write": Methods._write,
            "plan": PlanMethod.plan,
            "last": Methods._last,
            "wall": Methods._wall,
            "mesg": Methods._mesg,
            "tty": Methods._tty,
            "status": self._status,
            "talk": TalkMethods.talk,
            "talk_end": TalkMethods.talk_end,
            "channel_check": ChannelCheckMethods.check,
        }
        return self

    @property
    def names(self) -> tuple[str, ...]:
        """The served method names."""
        return ("read", "talk_read", *self._table, *self._sessions.names)

    async def call(
        self, attachment: Attachment, method: str, raw: dict[str, JsonValue]
    ) -> Outcome:
        """Run *method* for *attachment* and return its wire result.

        The result is ``{"data": <the command's JSON payload>, "error": bool,
        "text": <the command's display text>}``.  The engine renders the text once,
        so every client prints the same words.  A payload that cannot be
        serialised raises, rather than being turned into a string.

        Raises:
            RefusalError: The method is unknown or its params are invalid.
        """
        session = attachment.session
        async with session.requests(method):
            reads = {"read": self._read.read, "talk_read": self._talk_read.read}
            if method in reads:
                return await reads[method](attachment, Params(method, raw))
            # Passive status checks must not change the activity clock used for routing.
            passive_who = method == "who" and raw.get("passive") is True
            if method != "status" and not passive_who:
                await count_activity(session)
            if method in self._sessions.names:
                result = await self._sessions.call(session, method, Params(method, raw))
                return Outcome(self._outcome(result))
            if await _unavailable(attachment, method):
                not_ready = TalkMethods.reply(session.context, TalkMethods.NOT_READY)
                return Outcome(self._outcome(not_ready))
            handler = self._table.get(method)
            if handler is None:
                msg = f"unknown method {method!r}; served: {', '.join(self.names)}"
                raise RefusalError.of(ErrorCode.UNKNOWN_METHOD, msg)
            result = await handler(session.context, Params(method, raw))
            return Outcome(self._outcome(result))

    @staticmethod
    async def _read_talk(reader: Attachment, params: Params) -> dict[str, JsonValue]:
        result = await TalkMethods.talk_read(reader.session.context, params)
        return Methods._outcome(result)

    @staticmethod
    def _outcome(result: CommandResult) -> dict[str, JsonValue]:
        data = _JSON.validate_python(to_jsonable_python(result.json_data))
        return {"data": data, "error": result.error, "text": result.text}

    @staticmethod
    async def _who(ctx: CliContext, p: Params) -> CommandResult:
        p.flag("passive", default=False)
        p.done()
        return await commands.who(ctx)

    @staticmethod
    async def _finger(ctx: CliContext, p: Params) -> CommandResult:
        user = p.text("user")
        p.done()
        return await commands.finger(ctx, user)

    @staticmethod
    async def _write(ctx: CliContext, p: Params) -> CommandResult:
        to, message = p.text("to"), p.text("message")
        p.done()
        return await commands.write(ctx, to, message)

    @staticmethod
    async def _last(ctx: CliContext, p: Params) -> CommandResult:
        user, count = p.text("user", ""), p.integer("count", 25)
        p.done()
        return await commands.last(ctx, user, count)

    @staticmethod
    async def _wall(ctx: CliContext, p: Params) -> CommandResult:
        message, duration = p.text("message", ""), p.text("duration", "")
        clear, repo = p.flag("clear", default=False), p.text("repo", "")
        p.done()
        return await commands.wall(ctx, message, duration, clear=clear, repo=repo)

    @staticmethod
    async def _mesg(ctx: CliContext, p: Params) -> CommandResult:
        value = p.text("value")
        p.done()
        return await commands.mesg(ctx, value)

    @staticmethod
    async def _tty(ctx: CliContext, p: Params) -> CommandResult:
        name = p.text("name", "")
        p.done()
        return await commands.tty(ctx, name)

    async def _status(self, ctx: CliContext, p: Params) -> CommandResult:
        passive = p.flag("passive", default=False)
        p.done()
        result = self._annotate_status(await commands.status(ctx))
        if passive:
            # A shared message can be consumed and replaced between polls.
            data = cast("dict[str, object]", result.json_data)
            data["arrival_mark"] = await ctx.relay.inbox_high_water(ctx.session_key)
        return result


async def _unavailable(reader: Attachment, method: str) -> bool:
    return method in TalkMethods.GATED and not await reader.session.talk.ready(
        TalkMethods.READY_SECONDS
    )
