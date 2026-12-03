"""Where a ``talk`` call is going: the resolved session and any invite it answers."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.commands._talk_relay import resolve_target
from biff.tty import parse_address

if TYPE_CHECKING:
    from biff.commands.talk import TalkContext
    from biff.talk_types import PendingInvite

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
        pending = ctx.talk.pending_invites.get(user)
        resolve_user, resolve_tty = (user, tty)
        if pending is not None and not tty:
            resolve_user, _, resolve_tty = pending.session_key.partition(":")
        relay_key, display = await resolve_target(ctx, resolve_user, resolve_tty)
        if pending is not None and pending.session_key != relay_key:
            pending = None
        return cls(
            user=user,
            relay_key=relay_key,
            display=display,
            resolve_tty=resolve_tty or "",
            pending=pending,
        )

    def invite_changed(self, ctx: TalkContext) -> bool:
        """Return whether the answered invite was replaced or withdrawn since.

        Resolving awaits, so the always-on talk subscription or the TTL sweep can
        supersede or withdraw the invite meanwhile; accepting then would connect
        to a stale session or consume a newer invite unchecked.
        """
        if self.pending is None:
            return False
        current = ctx.talk.pending_invites.get(self.user)
        return current is None or current.session_key != self.pending.session_key
