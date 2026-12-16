"""``biff last`` — show session login/logout history."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.daemon.domain.history_format import format_last, pair_events
from biff.daemon.operations.cli_context import CliContext
from biff.wire.command_result import CommandResult
from biff.wire.tty import build_session_key

if TYPE_CHECKING:
    from biff.wire.models import SessionEvent


def _entry(
    login: SessionEvent, logout: SessionEvent | None, active_keys: set[str]
) -> dict[str, object]:
    """Return the JSON row for one login and its logout, if it has one."""
    return {
        "user": login.user,
        "tty": login.tty_name or login.tty[:8] or "-",
        "login": login.timestamp.isoformat(),
        "logout": logout.timestamp.isoformat() if logout else None,
        "active": login.session_key in active_keys,
    }


async def last(ctx: CliContext, user: str, count: int) -> CommandResult:
    """Show session login/logout history."""
    count = max(1, min(count, 100))
    filter_user = user.strip().removeprefix("@") if user else None

    events = await ctx.relay.get_wtmp(user=filter_user, count=count * 2)
    if not events:
        return CommandResult(text="No session history.", json_data=[])

    current_sessions = await ctx.relay.get_sessions_for_repos(ctx.visible_repos)
    active_keys = {build_session_key(s.user, s.tty) for s in current_sessions}
    pairs = pair_events(events)[:count]
    return CommandResult(
        text=format_last(pairs, active_keys),
        json_data=[_entry(login, logout, active_keys) for login, logout in pairs],
    )
