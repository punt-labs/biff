"""Where a ``talk`` call is going: the resolved session and any invite it answers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.session_address import SessionAddress
from biff.wire.tty import parse_address

if TYPE_CHECKING:
    from biff.daemon.operations.talk import TalkContext
    from biff.wire.talk_types import PendingInvite

__all__ = ["TalkTarget"]


@final
@dataclass(frozen=True, slots=True)
class TalkTarget:
    """One ``talk`` address resolved to a live session.

    ``pending`` is the invite this call answers, or ``None`` when that session
    has not invited us: absence is the ordinary case of a fresh invite or a line.
    """

    user: str
    relay_key: str
    display: str
    resolve_tty: str
    pending: PendingInvite | None  # None: the session has not invited us

    @classmethod
    async def resolve(cls, ctx: TalkContext, to: str) -> Self:
        """Resolve *to*, preferring the session of a pending invite from its user.

        The invite is peeked, never consumed: resolving can still fail (offline,
        ambiguous tty), and a consumed invite could then no longer be accepted.
        An invite from another session than the one *to* names is not answered,
        matched by the session's current name so a renamed inviter is still found.

        Raises:
            ValueError: The address names no live session, or names the caller.
            OSError: Relay presence cannot be read.
            ConnectionError: The network relay cannot establish a connection.
            TimeoutError: The presence query exceeds its deadline.
            nats.errors.Error: The NATS presence query fails.
        """
        user, tty = parse_address(to)
        pending = ctx.talk.inbox.pending_invites.get(user)
        resolve_user, resolve_tty = (user, tty)
        if pending is not None and not tty:
            resolve_user, _, resolve_tty = pending.session_key.partition(":")
        relay_key, display = await cls._live_session(ctx, resolve_user, resolve_tty)
        if pending is not None and pending.session_key != relay_key:
            pending = None
        return cls(
            user=user,
            relay_key=relay_key,
            display=display,
            resolve_tty=resolve_tty or "",
            pending=pending,
        )

    @staticmethod
    async def _live_session(
        ctx: TalkContext, user: str, tty: str | None
    ) -> tuple[str, str]:
        """Resolve an address to ``(relay_key, display)``; raise if the user is offline.

        Talk is session-scoped (DES-043): the address must name a live session.
        ``SessionAddress.talk_target`` maps a ``user:tty`` (or friendly
        ``tty_name``) to the peer's identity key, refusing a bare user or the
        caller's own session.
        """
        all_sessions = await ctx.relay.get_sessions_for_repos(ctx.visible_repos)
        if not any(s.user == user for s in all_sessions):
            msg = f"{user} is not online."
            raise ValueError(msg)
        return SessionAddress(all_sessions, ctx.config.repo_name).talk_target(
            user, tty, sender_key=ctx.session_key
        )

    def invite_changed(self, ctx: TalkContext) -> bool:
        """Return whether the answered invite was replaced or withdrawn since.

        Resolving awaits, so the always-on talk subscription or the TTL sweep can
        supersede or withdraw the invite meanwhile; accepting then would connect
        to a stale session or consume a newer invite unchecked.
        """
        if self.pending is None:
            return False
        current = ctx.talk.inbox.pending_invites.get(self.user)
        return current is None or current.session_key != self.pending.session_key
