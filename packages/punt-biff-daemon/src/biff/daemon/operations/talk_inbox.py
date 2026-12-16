"""The frames and invites a talk session has received and not yet answered."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.pending_invites import PendingInvites, Restoration
from biff.daemon.domain.talk_queue import MAX_TALK_QUEUE, TalkQueue
from biff.wire.invite_expiry import PENDING_INVITE_TTL, InviteExpiry

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from biff.wire.talk_types import PendingInvite, TalkNotification

__all__ = ["TalkInbox"]

_EXPIRY = InviteExpiry(PENDING_INVITE_TTL)


@final
class TalkInbox:
    """The bounded queue of received frames and the invites already drained.

    An invite rides the queue until a read drains it into the pending set; an
    invite older than ``PENDING_INVITE_TTL`` is aged out from both, whenever
    invites are read or answered and never on a timer.
    """

    __slots__ = ("_owed_accept", "_pending", "_queue")

    _pending: PendingInvites
    _queue: TalkQueue
    # None is "no mutual-invite accept is owed", not a failure.
    _owed_accept: TalkNotification | None

    def __new__(cls) -> Self:
        """Create an inbox with nothing queued and nothing pending."""
        self = super().__new__(cls)
        self._pending = PendingInvites()
        self._queue = TalkQueue(MAX_TALK_QUEUE)
        self._owed_accept = None
        return self

    @property
    def pending(self) -> PendingInvites:
        """The invites a read has drained, awaiting an answer."""
        return self._pending

    @property
    def queue(self) -> TalkQueue:
        """The received frames a read has not yet drained."""
        return self._queue

    @property
    def pending_invites(self) -> Mapping[str, PendingInvite]:
        """User-to-invite map of invites awaiting a response.

        Each value carries the inviter's session key (so the accept hint
        names a session) and monotonic arrival time.  An invite past
        ``PENDING_INVITE_TTL`` is aged out as it is read.
        """
        self.expire_stale_invites()
        return self._pending.snapshot()

    def peek(self) -> tuple[tuple[TalkNotification, ...], dict[str, PendingInvite]]:
        """Return the queued frames and the pending invites, draining neither."""
        self.expire_stale_invites()
        return self._queue.notifications(), self._pending.snapshot()

    @property
    def queued(self) -> int:
        """Number of notifications waiting to be drained."""
        self.expire_stale_invites()
        return len(self._queue)

    @property
    def queued_invite_users(self) -> tuple[str, ...]:
        """Distinct senders of undrained invite frames still in the queue.

        An invite rides the queue until ``talk_read`` drains it into the
        pending set; before then the ``[TALK]`` marker must read as an invite
        ("wants to talk"), not a chat message, so a fresh unsolicited invite
        directs the agent to accept rather than to read a phantom message.
        Order-preserving and de-duplicated so a repeated inviter is named once.
        """
        self.expire_stale_invites()
        return self._queue.invite_senders()

    def take_dropped(self) -> int:
        """Return how many frames overflow dropped since the last call, and reset."""
        return self._queue.take_dropped()

    def requeue(self, notifs: Sequence[TalkNotification]) -> None:
        """Give back frames a cut-off read took; see ``TalkQueue.requeue``."""
        self._queue.requeue(notifs)

    def withdraw(self, inviter: str, withdraw_key: str) -> bool:
        """Cancel an invite only when the frame's key matches (WithdrawArrive).

        An ``ntWithdraw`` frame carries the inviter's originating session key.
        The invite — whether already drained into the pending set or still
        queued and undrained — is cancelled only when that key equals the one
        recorded against it.  A frame whose key names a different session, or a
        user with no matching pending invite, is a foreign withdrawal and
        dropped with no state change (notification.tex WithdrawForeign): core
        NATS gives no cross-session ordering, so a late withdrawal from an
        earlier session must not disturb a live invite from a later one.  This
        is the withdrawal-side mirror of the accept consent guard (DES-043).
        Returns ``True`` when something was removed, so the caller re-derives
        the description.
        """
        matched = self._pending.withdraw(inviter, withdraw_key)
        return self._queue.withdraw(inviter, withdraw_key) or matched

    def absorb_invites(self) -> None:
        """Move invites waiting in the queue into the pending set.

        Other frames keep their place.
        """
        for queued in self._queue.take_invites():
            self._pending.record(queued.notif, arrived=queued.arrived)

    def expire_stale_invites(self, *, now: float | None = None) -> int:
        """Reap invites older than the TTL, drained or not; return the count.

        notification.tex ExpirePendingInvite: an invite whose monotonic age
        reaches ``PENDING_INVITE_TTL`` is removed.  It runs when invites are
        read or answered, never on a timer (DES-087).  The model holds every
        invite from arrival, so the backstop must cover both the drained
        invites and an *undrained* invite still sitting in the queue —
        otherwise a never-drained invite (a crashed inviter that never sends
        ``ntWithdraw``, an idle-but-alive agent) strands the ``[TALK]`` marker
        forever, since the marker is lit by the queued frame.  A fresh invite
        (age below the bound) survives, the observable difference from
        ``ntWithdraw`` (immediate).  The caller re-derives the talk description
        after a non-zero return.
        """
        clock = time.monotonic() if now is None else now
        held = len(self._pending)
        self._pending.age_out(_EXPIRY, clock)
        return held - len(self._pending) + self._queue.expire(_EXPIRY, clock)

    def consume_pending_invite(self, user: str) -> PendingInvite | None:
        """Pop and return the pending invite for *user*.

        One-shot: the pending invite is removed.  Returns ``None`` when no
        usable invite exists.  Keyless invites are never recorded, so a
        returned invite always names a session and carries the inviter's
        display tty — the caller sets ``partner_tty`` from it so the connected
        hint reads ``talk user:ttyN``, never the opaque session-key hex.
        """
        self.expire_stale_invites()
        return self._pending.pop(user)

    def restore_pending_invite(self, invite: PendingInvite) -> Restoration:
        """Re-insert an invite consumed by a failed accept; say what became of it.

        Its user still has an invite to accept (this one, or a newer one from
        another session, which the answer names), or a full list dropped it,
        or it reached its deadline while the accept failed.

        The accept pops the invite *before* publishing the accept frame; a
        failed publish would otherwise lose it, and a retry would send a fresh
        *outbound* invite instead of re-accepting.  A newer invite from the same
        user that arrived meanwhile is kept and the old one is not put back, so
        the restore never clobbers a supersession.  The invite keeps its first
        arrival, so it is reaped here once past its deadline, as on any read.
        """
        return self._pending.restore(invite, _EXPIRY, time.monotonic())

    @property
    def owed_accept(self) -> TalkNotification | None:
        """The mutual invite whose accept is owed and not yet sent, if any.

        The lower-key partner connects only on our accept (talk.tex
        ``MutualAutoAccept``), so it stays owed through every refused or
        cut-off send until one goes out or the talk ends.  ``None`` when
        nothing is owed.
        """
        return self._owed_accept

    def owe_accept(self, notif: TalkNotification) -> None:
        """Record that the accept answering the mutual invite *notif* is owed."""
        self._owed_accept = notif

    def forgive_accept(self) -> None:
        """Record that the talk ended, so no accept is owed."""
        self._owed_accept = None

    def accept_sent(self, owed: TalkNotification) -> None:
        """Record that the accept owed to *owed* went out.

        A talk that ended or was replaced while it was sending owes nothing
        now, and keeps whatever it owes instead.
        """
        if self._owed_accept is owed:
            self._owed_accept = None
