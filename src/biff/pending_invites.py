"""The talk invites drained from the queue and waiting for an answer."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum, auto
from typing import TYPE_CHECKING, Self, final

from biff.wire.talk_types import PendingInvite

if TYPE_CHECKING:
    from biff.wire.invite_expiry import InviteExpiry
    from biff.wire.talk_types import TalkNotification

__all__ = ["MAX_PENDING_INVITES", "PendingInvites", "Restoration", "Restored"]

logger = logging.getLogger(__name__)

MAX_PENDING_INVITES = 100
"""Bound on the pending-invite set (notification.tex ``maxPending``).

The drop-oldest analog of the talk queue bound (DES-044): without it a peer
forging invites from a stream of distinct sessions could grow the set without
limit even as the queue stays bounded.  At the cap a new inviter drops the
oldest invite by arrival, which is the new one itself when it arrived before
every invite held (an invite put back after a failed accept keeps its first
arrival); superseding an existing inviter overwrites in place and never drops.
"""


class Restored(Enum):
    """What became of an invite a failed accept put back."""

    KEPT = auto()
    """It can be accepted again."""
    SUPERSEDED = auto()
    """Another session of its user invited meanwhile; that invite stays instead."""
    DROPPED = auto()
    """Newer inviters filled the list, and it was the oldest."""
    EXPIRED = auto()
    """It reached its deadline while the accept failed."""


@dataclass(frozen=True, slots=True)
class Restoration:
    """The answer to a put-back: what became of the invite, and what is listed."""

    outcome: Restored
    listed: PendingInvite
    """The user's invite listed after the put-back: the newer one when
    superseded, else the one put back (listed only when kept).  Read from the
    same aging as *outcome*, so a later look that finds it gone cannot
    contradict the answer."""

    def next_step(self, *, busy: bool = False) -> str:
        """Say what to do next, given what became of the invite put back.

        A newer invite from another session of the same user is named by the
        command that accepts it: "try again" with the old address would send
        a new invite, and with the bare user would accept a session never
        answered.  The command comes only from
        :attr:`~biff.wire.talk_types.PendingInvite.accept_command`, which prints no
        address outside the ``talk`` grammar: the newer invite's tty is the
        sender's text.  The newer invite is the one the put-back listed, never
        looked up again: it may age out in between.  *busy* says the session is
        in a talk or an invite with another session, which refuses that accept
        until talk_end.
        """
        if self.outcome is not Restored.SUPERSEDED:
            return _NEXT_STEP[self.outcome]
        newer = self.listed
        said = f"{newer.user} invited you again from another session"
        command = newer.accept_command
        if not command:
            return f"{said}."
        after = (
            "after talk_end (it withdraws your invite or ends your talk), "
            if busy
            else ""
        )
        return f"{said}; {after}{command} accepts that invite."


_NEXT_STEP = {
    Restored.KEPT: "try again.",
    Restored.DROPPED: (
        "their invite was dropped from your full list of invites, "
        "so ask them to invite you again."
    ),
    Restored.EXPIRED: "their invite expired, so ask them to invite you again.",
}
"""What to do after a put-back, by its outcome; a superseded one names the newer
invite itself (:meth:`Restoration.next_step`)."""


@final
class PendingInvites:
    """Invites awaiting an answer, one per inviting user (``pendingInvites``).

    The newest invite from a user supersedes the older one, the set is bounded
    at :data:`MAX_PENDING_INVITES`, and only an invite that names a session is
    ever recorded.
    """

    __slots__ = ("_by_user",)

    _by_user: dict[str, PendingInvite]

    def __new__(cls) -> Self:
        """Create an empty set."""
        self = super().__new__(cls)
        self._by_user = {}
        return self

    def __len__(self) -> int:
        """Return how many invites are waiting."""
        return len(self._by_user)

    def snapshot(self) -> dict[str, PendingInvite]:
        """Return a copy of the user-to-invite map."""
        return dict(self._by_user)

    def record(self, notif: TalkNotification, *, arrived: float | None = None) -> None:
        """Record an invite (notification.tex TalkInviteArrive).

        Construction is the single validation gate: a frame whose session key
        does not name a session is rejected by
        :meth:`PendingInvite.from_notification` and dropped with a debug log,
        since it could only render a bare ``talk user`` hint that fails at the
        prompt (HintNamesSession).

        *arrived* carries the frame's original enqueue time so the TTL window is
        anchored to arrival, not to drain time; ``None`` means now.

        At the cap a new inviter drops the oldest by arrival time, not by
        insertion order: superseding an inviter refreshes its ``arrived``
        without moving its key.  A frame older than every invite held is the
        one dropped (notification.tex TalkInviteArriveOverflow and
        TalkInviteArriveTooOld).
        """
        try:
            invite = PendingInvite.from_notification(notif, arrived=arrived)
        except ValueError:
            logger.debug("dropping malformed invite frame")
            return
        self._put(invite)

    def withdraw(self, inviter: str, withdraw_key: str) -> bool:
        """Drop *inviter*'s invite if it came from *withdraw_key*; say whether.

        A withdrawal naming another session is foreign and changes nothing
        (notification.tex WithdrawForeign).
        """
        invite = self._by_user.get(inviter)
        if invite is None or invite.session_key != withdraw_key:
            return False
        del self._by_user[inviter]
        return True

    def consume_session(self, session_key: str) -> None:
        """Drop every invite from *session_key*, whatever user it names.

        Connecting to a session consumes its invite (talk.tex removes every
        entry whose value is ``partnerKey``): the match is the key, so a frame
        that names another user cannot leave the partner's invite.
        """
        self._by_user = {
            user: invite
            for user, invite in self._by_user.items()
            if invite.session_key != session_key
        }

    def pop(self, user: str) -> PendingInvite | None:
        """Remove and return *user*'s invite; ``None`` when there is none."""
        return self._by_user.pop(user, None)

    def restore(
        self, invite: PendingInvite, expiry: InviteExpiry, clock: float
    ) -> Restoration:
        """Put back an invite a failed accept took, unless a newer one arrived.

        talk.tex treats a failed accept as one that never happened, so the list
        becomes what it would be had the invite never been taken.  A new
        inviter may have filled the place it left, so the bound holds here as
        it does for :meth:`record`: the oldest by arrival is dropped, which may
        be the invite put back or another inviter's, exactly the one that new
        arrival would have dropped had the invite stayed.  It keeps its first
        arrival, so the accept may have outlasted it: *expiry* ages the set out
        at *clock* before the answer.  Say whether that invite can still be
        accepted and, when not, why: an invite from another session of its user
        replaced it, or it expired (whether or not the list was also full), or
        the full list dropped it.
        """
        if invite.user not in self._by_user:
            self._put(invite)
        self.age_out(expiry, clock)
        if (current := self._by_user.get(invite.user)) is not None:
            if current.session_key == invite.session_key:
                return Restoration(Restored.KEPT, current)
            return Restoration(Restored.SUPERSEDED, current)
        if expiry.pending({invite.user: invite}, clock):
            return Restoration(Restored.DROPPED, invite)
        return Restoration(Restored.EXPIRED, invite)

    def _put(self, invite: PendingInvite) -> None:
        """Keep *invite*; a new inviter at the cap drops the oldest by arrival.

        The oldest may be *invite* itself: an invite put back after a failed
        accept keeps its first arrival, so it never displaces a newer one.
        """
        invites = self._by_user
        if invite.user not in invites and len(invites) >= MAX_PENDING_INVITES:
            oldest = min(invites, key=lambda u: invites[u].arrived)
            if invite.arrived < invites[oldest].arrived:
                self._dropped(invite.user)
                return
            del invites[oldest]
            self._dropped(oldest)
        invites[invite.user] = invite

    @staticmethod
    def _dropped(inviter: str) -> None:
        """Log the invite the cap drops: nothing else will name it."""
        logger.info(
            "pending invites at %d: dropped the oldest, from %s",
            MAX_PENDING_INVITES,
            inviter,
        )

    def age_out(self, expiry: InviteExpiry, clock: float) -> None:
        """Drop the invites *expiry* says are too old at *clock*."""
        self._by_user = expiry.pending(self._by_user, clock)
