"""When each listed talk invite ends, by this client's clock."""

from __future__ import annotations

import time
from typing import Final, Self, final

from biff.wire.invite_expiry import PENDING_INVITE_TTL

__all__ = ["InviteClock"]

_clock = time.monotonic  # replaced by a test that moves time

type Invite = tuple[str, str]
"""A sender and the tty it invited from."""

_NEVER: Final = float("inf")


@final
class InviteClock:
    """Tracks the end of every invite a snapshot lists.

    biffd drops an invite ``PENDING_INVITE_TTL`` after queueing it and sends no event
    when it does.  An invite is listed no earlier than it was queued, so it has
    ended by that long after it was first listed here.  One still listed after that
    was queued again, so it counts from now.  Mail arriving meanwhile starts nothing
    again, and the wait is never a time already gone.
    """

    __slots__ = ("_first_seen",)

    _first_seen: dict[Invite, float]

    def __new__(cls) -> Self:
        """Start with no invite seen."""
        self = super().__new__(cls)
        self._first_seen = {}
        return self

    def see(self, invites: tuple[Invite, ...]) -> None:
        """Take *invites* as the ones listed now."""
        now = _clock()
        seen = self._first_seen
        self._first_seen = {
            i: seen[i] if i in seen and seen[i] + PENDING_INVITE_TTL > now else now
            for i in invites
        }

    def wait(self) -> float:
        """Return seconds until the first listed invite ends; infinite with none."""
        now = _clock()
        return min(
            (t + PENDING_INVITE_TTL - now for t in self._first_seen.values()),
            default=_NEVER,
        )

    def live(self, invites: tuple[Invite, ...]) -> tuple[Invite, ...]:
        """Return the *invites* that have not ended yet."""
        now = _clock()
        return tuple(
            i
            for i in invites
            if self._first_seen.get(i, now) + PENDING_INVITE_TTL > now
        )

    def forget(self) -> None:
        """Drop every invite: the session changed."""
        self._first_seen = {}
