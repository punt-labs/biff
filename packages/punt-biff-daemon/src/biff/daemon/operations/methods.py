"""The daemon's methods: one per command object, each returning wire data."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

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
    from biff.daemon.operations.sessions import SessionTable
    from biff.wire.command_result import CommandResult
    from biff.wire.session_store_port import SessionStore

__all__ = ["Methods"]

_JSON: TypeAdapter[JsonValue] = TypeAdapter(JsonValue)

type Handler = Callable[[CliContext, Params], Awaitable[CommandResult]]

_POLLS = frozenset({"status", "talk_read"})
"""The methods that are not work: an empty look must not move the activity clock
that routes mail (a ``read`` is one too, and stamps only when it finds mail)."""


@final
class Methods:
    """Dispatches a method name to its command object."""

    __slots__ = ("_annotate_status", "_read", "_sessions", "_table")

    _table: dict[str, Handler]
    _sessions: SessionMethods
    _read: ReadMethod
    _annotate_status: Callable[[CommandResult], CommandResult]

    def __new__(
        cls,
        records: SessionStore,
        live: SessionTable,
        read_budget: int | None = None,
        *,
        annotate_status: Callable[[CommandResult], CommandResult],
    ) -> Self:
        """Create the table of every served method.

        *records* and *live* serve the ``session_*`` methods.  *read_budget* is the most
        mail, in bytes of JSON, one ``read`` reply carries; the rest stays
        unread for the next ``read``.
        """
        self = super().__new__(cls)
        self._sessions = SessionMethods(records, live)
        self._read = ReadMethod(read_budget)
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
            "talk_read": TalkMethods.talk_read,
            "talk_end": TalkMethods.talk_end,
            "channel_check": ChannelCheckMethods.check,
        }
        return self

    @property
    def names(self) -> tuple[str, ...]:
        """The served method names."""
        return ("read", *self._table, *self._sessions.names)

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
        attachment.require_method(method)
        session = attachment.session
        async with session.requests(method):
            if method == "read":
                return await self._read.read(attachment, Params(method, raw))
            if method not in _POLLS:
                await count_activity(session)
            if method in self._sessions.names:
                result = await self._sessions.call(
                    attachment, method, Params(method, raw)
                )
                return self._outcome(result)
            if method in TalkMethods.GATED and not await session.talk.ready(
                TalkMethods.READY_SECONDS
            ):
                not_ready = TalkMethods.reply(session.context, TalkMethods.NOT_READY)
                return self._outcome(not_ready)
            handler = self._table.get(method)
            if handler is None:
                msg = f"unknown method {method!r}; served: {', '.join(self.names)}"
                raise RefusalError.of(ErrorCode.UNKNOWN_METHOD, msg)
            return self._outcome(await handler(session.context, Params(method, raw)))

    @staticmethod
    def _outcome(result: CommandResult) -> Outcome:
        data = _JSON.validate_python(to_jsonable_python(result.json_data))
        return Outcome({"data": data, "error": result.error, "text": result.text})

    @staticmethod
    async def _who(ctx: CliContext, p: Params) -> CommandResult:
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
        p.done()
        return self._annotate_status(await commands.status(ctx))
