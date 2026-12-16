"""``biff finger`` — check what a user is working on."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.role_source import RoleSource
from biff.daemon.domain.session_address import SessionAddress
from biff.daemon.operations.cli_context import CliContext
from biff.wire.command_result import CommandResult
from biff.wire.formatting import format_finger, format_finger_multi
from biff.wire.presence_liveness import live_sessions
from biff.wire.tty import parse_address

if TYPE_CHECKING:
    from biff.wire.models import UserSession


@dataclass(frozen=True, slots=True)
class _Answer:
    """What finger says about one address: its text, its JSON and whether it failed."""

    text: str
    data: object
    error: bool


@final
class _Finger:
    """Answers finger for one address against the live sessions."""

    __slots__ = ("_repo_name", "_sessions", "_teams")

    _repo_name: str
    _sessions: list[UserSession]
    _teams: RoleSource

    def __new__(
        cls, sessions: list[UserSession], repo_name: str, teams: RoleSource
    ) -> Self:
        """Answer from *sessions*, finding tty addresses within *repo_name*."""
        self = super().__new__(cls)
        self._sessions = sessions
        self._repo_name = repo_name
        self._teams = teams
        return self

    def answer(self, addr: str) -> _Answer:
        """Return what finger says about *addr*, a ``user`` or ``user:tty``."""
        try:
            user, tty = parse_address(addr)
        except ValueError as exc:
            return _Answer(str(exc), {"error": str(exc)}, error=True)
        if tty:
            session = SessionAddress(self._sessions, self._repo_name).find(user, tty)
            if session is None:
                return _Answer(
                    f"Login: {user}\nNo session on tty {tty}.",
                    {"error": f"No session on tty {tty}."},
                    error=True,
                )
            return _Answer(
                format_finger(session, self._teams.roles_of(session.user)),
                session.model_dump(mode="json"),
                error=False,
            )
        sessions = [s for s in self._sessions if s.user == user]
        if not sessions:
            return _Answer(
                f"Login: {user}\nNever logged in.",
                {"error": f"{user} never logged in."},
                error=True,
            )
        return _Answer(
            format_finger_multi(sessions, self._teams.roles_of(user)),
            [s.model_dump(mode="json") for s in sessions],
            error=False,
        )


async def finger(ctx: CliContext, user: str) -> CommandResult:
    """Check what one or more users are working on.

    Accepts space-separated addresses: ``user1 user2 user3``.
    """
    # Availability check: only consider sessions that are actually live
    # (heartbeat within the liveness window), not dead ones lingering in
    # the KV until the storage TTL.
    all_sessions = live_sessions(
        await ctx.relay.get_sessions_for_repos(ctx.visible_repos)
    )
    asking = _Finger(all_sessions, ctx.config.repo_name, ctx.roles)
    answers = [asking.answer(addr) for addr in user.split()]
    return CommandResult(
        text="\n\n".join(a.text for a in answers),
        json_data=answers[0].data if len(answers) == 1 else [a.data for a in answers],
        error=any(a.error for a in answers),
    )
