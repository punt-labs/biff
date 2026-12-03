"""The talk invites drained from the queue and waiting for an answer."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.talk_types import PendingInvite

if TYPE_CHECKING:
    from biff.invite_expiry import InviteExpiry
    from biff.talk_types import TalkNotification

__all__ = ["MAX_PENDING_INVITES", "PendingInvites"]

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

    def pop(self, user: str) -> PendingInvite | None:
        """Remove and return *user*'s invite; ``None`` when there is none."""
        return self._by_user.pop(user, None)

    def restore(
        self, invite: PendingInvite, expiry: InviteExpiry, clock: float
    ) -> bool:
        """Put back an invite a failed accept took, unless a newer one arrived.

        A new inviter may have filled the place it left, so the bound holds here
        as it does for :meth:`record`, and the invite put back may be the one
        dropped.  It keeps its first arrival, so the accept may have outlasted
        it: *expiry* ages the set out at *clock* before the answer.  Return
        whether its user still has an invite to accept.
        """
        if invite.user not in self._by_user:
            self._put(invite)
        self.age_out(expiry, clock)
        return invite.user in self._by_user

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
