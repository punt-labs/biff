"""``biff doctor``'s end-to-end channel check: ask each session, report each answer.

For this user's running sessions, doctor has biffd send a channel check and wait for
the model's ``channel_ack`` (``biff.daemon.operations.channel_check_methods``).  Every
line is
informational: polling still delivers messages, so an unconfirmed channel never fails
doctor.  Relay-supplied names are stripped of control characters before printing.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Self, final

from biff.plugins.claude_code.channel_check_ask import (
    CheckNotSentError,
    DaemonAsk,
    SessionsNotListedError,
)
from biff.plugins.contract import CheckResult
from biff.wire.formatting import sanitized_address

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.plugins.claude_code.channel_check_ask import ChannelAsk
    from biff.wire.models import UserSession

__all__ = ["ChannelCheckReport"]

WAIT_SECONDS = 30.0
"""How long doctor waits for the sessions to acknowledge."""

_NAME = "Channel"
_NOT_CONFIRMED = (
    "channel not confirmed. The Channels lines above name what can block it; "
    "also check that Claude Code was started with biff's channel and that "
    "biff's server is connected"
)


@final
class ChannelCheckReport:
    """Ask biffd for the live sessions of some handles and turn answers into lines."""

    __slots__ = ("_asker", "_timeout", "_users")

    _asker: ChannelAsk
    _users: tuple[str, ...]
    _timeout: float

    def __new__(
        cls,
        users: tuple[str, ...],
        *,
        ask: Callable[[], ChannelAsk] = lambda: DaemonAsk.for_this_process(None),
        timeout: float = WAIT_SECONDS,
    ) -> Self:
        """Check the sessions of *users*, waiting up to *timeout* seconds.

        *ask* makes the biffd client that lists the sessions and sends the checks.
        """
        self = super().__new__(cls)
        self._asker = ask()
        self._users = users
        self._timeout = timeout
        return self

    async def results(self) -> tuple[CheckResult, ...]:
        """Return one line per live session, or the line saying why there is none.

        The ask is closed once the lines are in: a report is run once.
        """
        try:
            if not self._users:
                return (self._note("cannot check: no biff handle resolves here"),)
            try:
                live = await self._asker.live_sessions()
            except SessionsNotListedError as exc:
                listing = f"could not list the running biff sessions ({exc})"
                return (self._note(listing),)
            sessions = self._mine(live)
            if not sessions:
                nothing = "nothing to check: no running biff session"
                return (self._note(nothing, ok=True),)
            return tuple(await asyncio.gather(*(self._ask(s) for s in sessions)))
        finally:
            await self._asker.close()

    def _mine(self, live: tuple[UserSession, ...]) -> list[UserSession]:
        """Return the live sessions of the resolved handles, in handle order."""
        return [s for user in self._users for s in live if s.user == user]

    async def _ask(self, session: UserSession) -> CheckResult:
        name = sanitized_address(session.user, session.tty_name or session.tty)
        key = f"{session.user}:{session.tty}"
        try:
            is_live = await self._asker.confirmed(key, self._timeout)
        except CheckNotSentError as exc:
            return self._line(name, f"channel not confirmed (not sent: {exc})")
        if is_live:
            return self._line(name, "channel live", ok=True)
        return self._line(name, _NOT_CONFIRMED)

    @staticmethod
    def _line(name: str, message: str, *, ok: bool = False) -> CheckResult:
        text = f"{name}: {message}"
        return CheckResult(_NAME, passed=ok, message=text, required=False)

    @staticmethod
    def _note(message: str, *, ok: bool = False) -> CheckResult:
        return CheckResult(_NAME, passed=ok, message=message, required=False)
