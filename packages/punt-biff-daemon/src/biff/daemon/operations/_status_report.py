"""Build the ``biff status`` report: connection state, session and unread."""

from __future__ import annotations

from importlib.metadata import version as pkg_version
from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations._relay_counters import relay_counters_json
from biff.daemon.operations._relay_line import RelayLine
from biff.wire._formatting import format_idle
from biff.wire.command_result import CommandResult
from biff.wire.wall_format import format_wall_status_line

if TYPE_CHECKING:
    from biff.daemon.operations.cli_context import CliContext
    from biff.wire.models import UserSession, WallPost

__all__ = ["StatusReport"]


@final
class StatusReport:
    """Connection state, session info, pending messages and relay counters."""

    __slots__ = ("_ctx",)

    _ctx: CliContext

    def __new__(cls, ctx: CliContext) -> Self:
        """Report the status of the session of *ctx*."""
        self = super().__new__(cls)
        self._ctx = ctx
        return self

    async def build(self) -> CommandResult:
        """Read the relay and return the report, as text and as JSON."""
        ctx = self._ctx
        session = await ctx.relay.get_session(ctx.session_key)
        unread = (await ctx.relay.get_unread_summary(ctx.session_key)).count
        wall = await ctx.relay.get_wall()
        relay = RelayLine.of(ctx.relay, ctx.config.relay_url)
        tty_name = session.tty_name if session else ""  # no row: no name
        text = self._text(relay, session, tty_name, unread, wall)
        data = self._data(relay, tty_name, unread, wall)
        if ctx.activation is not None:
            activation = ctx.activation.status()
            text = f"{text}\n{activation}"
            data["activation"] = activation
        return CommandResult(text=text, json_data=data)

    def _text(
        self,
        relay: RelayLine,
        session: UserSession | None,
        tty_name: str,
        unread: int,
        wall: WallPost | None,
    ) -> str:
        ctx = self._ctx
        idle = format_idle(session.last_active) if session else "?"
        wall_line = format_wall_status_line(wall) if wall else "wall: (none)"
        plural = "" if unread == 1 else "s"
        return "\n".join(
            [
                f"biff {pkg_version('punt-biff-daemon')}",
                relay.text,
                f"user: {ctx.user}",
                f"session: {tty_name or 'cli'} ({ctx.tty[:8]}), idle {idle}",
                f"unread: {unread} message{plural}",
                wall_line,
            ]
        )

    def _data(
        self, relay: RelayLine, tty_name: str, unread: int, wall: WallPost | None
    ) -> dict[str, object]:
        ctx = self._ctx
        return {
            "version": pkg_version("punt-biff-daemon"),
            "relay": relay.name,
            "relay_dir": relay.directory,
            "relay_counters": relay_counters_json(ctx.relay),
            "user": ctx.user,
            "session_key": ctx.session_key,
            "tty_name": tty_name,
            "unread": unread,
            "wall": wall.model_dump(mode="json") if wall else None,
        }
