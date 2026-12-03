"""Shared ephemeral talk state machine — one model, one drain.

Models ``docs/specs/talk.tex``: the two-phase handshake, the bounded
notification queue, session-scoped delivery, and the mutual-invite
tie-break.  The biffd daemon (for the CLI and the REPL) and the in-process MCP
server each compose a single mutable :class:`TalkState` into their (frozen)
session context and feed every NATS talk notification into
:meth:`TalkState.receive`.  Both read it with :meth:`TalkState.drain_for_agent`:
biffd returns the read to a client, the MCP server returns it through a tool and
fires a tool-list-changed push.

Talk is ephemeral (BSD ``talk``): notifications ride NATS core pub/sub
with no durable inbox.  A dropped notification is simply lost, exactly
as a BSD talk invite evaporates when the inviter leaves.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from typing import TYPE_CHECKING, Self, final

from biff.invite_expiry import InviteExpiry
from biff.pending_invites import PendingInvites, Restoration
from biff.talk_frame import TalkFrame
from biff.talk_opening import TalkOpening
from biff.talk_types import (
    AgentDrain,
    QueuedNotification,
    TalkNotification,
    TalkPhase,
)

if TYPE_CHECKING:
    from collections.abc import Coroutine, Mapping, Sequence

    from biff.relay import Relay
    from biff.talk_types import PendingInvite

logger = logging.getLogger(__name__)

MAX_TALK_QUEUE = 100
"""Bound on the notification queue (talk.tex ``maxQueueLen``, DES-044).

An unbounded queue is a flood/DoS vector: a peer can enqueue faster than
the 2s poll drains, growing memory without limit.  The queue is capped
with drop-oldest so the newest ``MAX_TALK_QUEUE`` notifications are
always retained.
"""

PENDING_INVITE_TTL = 300.0
"""Seconds a pending talk invite survives unanswered (notification.tex
``maxInviteAge`` / ``ExpirePendingInvite``).

An invite whose inviter never returns and never sends an ``ntWithdraw``
would otherwise strand the ``[TALK]`` marker forever.  Invites older than
this are reaped when invites are read or answered.  Five minutes comfortably exceeds
several talk poll cycles (~1 min each), so a genuinely-waiting invite is
never reaped before the agent can act, while a stranded marker still
self-heals within a bounded, human-scale window.  ``ntWithdraw`` is the fast
clean path; this TTL is the crash/disconnect backstop.
"""

_EXPIRY = InviteExpiry(PENDING_INVITE_TTL)


@final
class TalkState:
    """Mutable ephemeral talk state for a single session (talk.tex ``TalkState``).

    Companion to the frozen ``CliContext``/``ServerState`` — holds the
    protocol state (phase, partner, pending invites) and the bounded
    notification queue that background NATS callbacks feed and the
    front-end poll drains.  Asyncio is single-threaded, so no locking
    is needed.
    """

    __slots__ = (
        "_crossed",
        "_dropped",
        "_my_key",
        "_my_tty",
        "_my_tty_name",
        "_my_user",
        "_opening",
        "_owed_accept",
        "_partner",
        "_partner_key",
        "_partner_tty",
        "_pending",
        "_phase",
        "_queue",
        "_relay",
        "_subscribed",
    )

    _relay: Relay
    _my_user: str
    _my_tty: str
    _my_tty_name: str
    _my_key: str
    _phase: TalkPhase
    _partner: str
    _partner_tty: str
    _partner_key: str
    _pending: PendingInvites
    _queue: deque[QueuedNotification]
    _opening: TalkOpening
    # None is "no mutual-invite accept is owed", not a failure.
    _owed_accept: TalkNotification | None
    _dropped: int
    _subscribed: bool
    _crossed: bool  # the partner accepted our invite too; see resume_invite

    def __new__(
        cls,
        *,
        relay: Relay,
        user: str,
        tty: str,
        session_key: str,
        tty_name: str = "",
    ) -> Self:
        """Create an idle talk state anchored to *session_key* (talk.tex Init)."""
        self = super().__new__(cls)
        self._relay = relay
        self._my_user, self._my_tty, self._my_key = user, tty, session_key
        self._my_tty_name = tty_name
        self._aim(TalkPhase.IDLE, user, tty, session_key)
        self._pending, self._queue = PendingInvites(), deque()
        self._opening, self._owed_accept = TalkOpening(), None
        self._dropped, self._subscribed = 0, False
        return self

    # -- Read-only state --

    @property
    def my_tty_name(self) -> str:
        """This session's display tty name, as stamped on outgoing frames.

        The single source for the ``reply_to`` address an invite body carries,
        so both front-ends render the same ``talk user:ttyN`` hint (canonical
        bare address, no ``@``) without one reaching for the
        process-wide ``PROCESS_SESSION.tty_name`` and the other for
        ``CliContext.tty_name``.
        """
        return self._my_tty_name

    @property
    def phase(self) -> TalkPhase:
        """The current talk phase."""
        return self._phase

    @property
    def partner(self) -> str:
        """The partner user, or our own user when idle (sentinel)."""
        return self._partner

    @property
    def partner_tty(self) -> str:
        """The partner's tty, or our own when idle (sentinel).

        Names the connected partner's session so the connected hint reads as
        ``talk user:tty`` (session-scoped, DES-043) rather than a bare
        ``user`` that fails resolution when the partner has several sessions.
        """
        return self._partner_tty

    @property
    def partner_key(self) -> str:
        """The partner session key — the accept consent anchor (DES-043)."""
        return self._partner_key

    @property
    def partner_display(self) -> str:
        """The partner address as ``user:tty`` (or bare ``user`` when tty-less).

        The session-scoped form ``/who`` shows and ``talk user:tty`` resolves,
        used when naming the current partner in a "already in a talk" refusal.
        """
        return ":".join(filter(None, (self._partner, self._partner_tty)))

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
        return tuple(q.notif for q in self._queue), self._pending.snapshot()

    @property
    def queued(self) -> int:
        """Number of notifications waiting to be drained."""
        self.expire_stale_invites()
        return len(self._queue)

    @property
    def has_pending_traffic(self) -> bool:
        """Whether new inbound traffic is waiting to be drained right now.

        True when frames are queued or an invite already sits in
        ``pendingInvites`` (drained but unanswered).  ``talk_listen`` blocks on
        this so an invite that drained into ``pendingInvites`` with an empty
        queue returns at once, while a bare open connection with an empty queue
        keeps waiting for the partner's next frame — a live connection is not,
        by itself, new traffic to surface.
        """
        return bool(self.queued or self._pending)

    @property
    def queued_invite_users(self) -> tuple[str, ...]:
        """Distinct senders of undrained invite frames still in the queue.

        An invite rides the queue until ``talk_read`` drains it into
        ``pendingInvites``; before then the ``[TALK]`` marker must read as an
        invite ("wants to talk"), not a chat message, so a fresh unsolicited
        invite directs the agent to accept rather than to read a phantom
        message.  Order-preserving and de-duplicated so a repeated inviter is
        named once.
        """
        self.expire_stale_invites()
        queue = self._queue
        return tuple(dict.fromkeys(q.notif.nfrom for q in queue if q.notif.is_invite))

    # -- Receive (talk.tex ReceiveNotification family) --

    def receive(self, raw: Mapping[str, object]) -> bool:
        """Enqueue a talk notification, applying the session-scope filters.

        Drops self-echo (``nfromKey == myKey``).  Every *modeled* talk frame
        (invite, accept, message, end, withdraw) is session-scoped: it is
        dropped unless ``nto == myKey`` (talk.tex ``ReceiveNotForSession``), so
        a forged or reordered frame with a foreign or empty ``nto`` — a typed
        ``message`` included — cannot apply to all of our sessions (DES-043).
        A wake poke — a mail/wall notification riding the talk subject with a
        missing or unrecognized ``type`` — is not a modeled talk frame: it is
        diverted *before* the session filter, wakes the poller (returns
        ``True``), but is *never* enqueued, so a ``/write`` mail body cannot
        surface as a phantom talk message.  On overflow, drops the oldest to
        retain the newest ``MAX_TALK_QUEUE`` (drop-oldest).  Returns ``True``
        when the frame should wake the poller (a real frame was enqueued, or a
        wake poke was accepted).
        """
        notif = TalkNotification.from_payload(raw)
        if notif.nfrom_key == self._my_key:
            return False  # ReceiveSelfEcho
        if notif.is_wake_poke:
            return True  # mail/wall poke — diverted before the session filter
        if notif.nto != self._my_key:
            return False  # ReceiveNotForSession — every modeled frame is scoped
        if notif.is_withdraw:
            return self._withdraw(notif.nfrom, notif.nfrom_key)  # WithdrawArrive
        self._note_crossing(notif)
        if len(self._queue) >= MAX_TALK_QUEUE:
            self._queue.popleft()  # ReceiveOverflow — drop-oldest
            if not self._dropped:  # once per overflow, however long the flood
                logger.warning("talk queue full: dropping the oldest frames")
            self._dropped += 1
        self._queue.append(QueuedNotification(notif, time.monotonic()))
        return True

    @property
    def subscribed(self) -> bool:
        """Whether the server holds the subscription that feeds this state."""
        return self._subscribed

    def confirm_subscription(self) -> None:
        """Record that the server holds the feed's subscription."""
        self._subscribed = True

    def lose_subscription(self) -> None:
        """Record that the feed's subscription is gone or not yet confirmed."""
        self._subscribed = False

    def take_dropped(self) -> int:
        """Return how many frames overflow dropped since the last call, and reset."""
        dropped, self._dropped = self._dropped, 0
        return dropped

    def _withdraw(self, inviter: str, withdraw_key: str) -> bool:
        """Cancel an invite only when the frame's key matches (WithdrawArrive).

        An ``ntWithdraw`` frame carries the inviter's originating session key.
        The invite — whether already drained into ``_pending`` or still queued
        and undrained — is cancelled only when that key equals the one recorded
        against it.  A frame whose key names a different session, or a user with
        no matching pending invite, is a foreign withdrawal and dropped with no
        state change (notification.tex WithdrawForeign): core NATS gives no
        cross-session ordering, so a late withdrawal from an earlier session
        must not disturb a live invite from a later one.  This is the
        withdrawal-side mirror of the accept consent guard (DES-043).  Returns
        ``True`` when something was removed, so the caller wakes the poller and
        re-derives the description.
        """
        matched = self._pending.withdraw(inviter, withdraw_key)
        before = len(self._queue)
        self._queue = deque(
            q
            for q in self._queue
            if not (
                q.notif.is_invite
                and q.notif.nfrom == inviter
                and q.notif.nfrom_key == withdraw_key
            )
        )
        return matched or len(self._queue) != before

    # -- Drain (talk.tex Drain* operations) --

    def drain_idle(self) -> list[TalkNotification]:
        """Drain the queue while idle; record invites in ``pendingInvites``.

        Mirrors talk.tex ``DrainInvite``: each invite maps its sender to
        the invite's originating session key so a later ``talk`` command
        can target its accept.  A newer invite supersedes the older one
        (function override).  Returns every drained notification for the
        front-end to render.
        """
        drained = self._drain_queued()
        for q in drained:
            if q.notif.is_invite:
                self._pending.record(q.notif, arrived=q.arrived)
        return [q.notif for q in drained]

    def drain_connected(self) -> tuple[list[TalkNotification], bool]:
        """Drain the queue while connected; surface messages and remote hangup.

        Mirrors talk.tex ``DrainMessage`` (a message is displayed) and
        ``DrainEnd`` (an end frame returns us to idle).  Invites and
        accepts are protocol noise here and dropped.  A message or end whose
        originating key is not the connected partner's is a foreign frame
        (talk.tex ``DrainForeignMessage`` / ``DrainForeignEnd``): it is
        dequeued and skipped so a forged frame cannot inject a line into the
        conversation or hang it up.  Returns ``(notifications, ended)`` where
        *ended* is ``True`` when the partner hung up; on hangup the state
        resets to idle.
        """
        surfaced: list[TalkNotification] = []
        ended = False
        for q in self._drain_queued():
            notif = q.notif
            if notif.is_invite or notif.is_accept:
                self._note_crossing(notif)
                continue
            if notif.nfrom_key != self._partner_key:
                continue  # DrainForeignMessage / DrainForeignEnd — not the partner
            if notif.is_end:
                ended = True
            surfaced.append(notif)
        if ended:
            self.reset()
        return surfaced, ended

    def drain_for_agent(self) -> AgentDrain:
        """Drain the whole queue in one non-modal pass for the MCP agent.

        Records invites in ``pendingInvites`` (talk.tex DrainInvite), lets
        an accept from the invited session complete an outstanding invite
        (DrainAcceptWhileInviting / MutualAutoAccept), surfaces messages,
        and resets to idle on the connected partner's hangup (DrainEnd).
        An ``end`` frame drives a reset only in the connected phase, since
        talk.tex ``DrainEnd`` (and ``DrainForeignEnd``) guard
        ``phase = tpConnected``: a forged or stray end while inviting or idle
        is dequeued and dropped, never a reset, so it cannot cancel an
        outgoing invite.  While connected, a message or end from a key other
        than the partner's is a foreign frame (``DrainForeignMessage`` /
        ``DrainForeignEnd``), dequeued and skipped — never surfaced, never a
        hangup — so a forged frame cannot inject a line or tear down the
        conversation.  Returns an :class:`AgentDrain` snapshot; the ``talk``
        tool then decides whether to accept, connect, or invite.
        """
        self.expire_stale_invites()
        messages: list[TalkNotification] = []
        ended = False
        auto_accept: TalkNotification | None = None
        for q in self._drain_queued():
            notif = q.notif
            if notif.is_invite:
                if self._absorb_invite(notif, arrived=q.arrived):
                    # Higher-key mutual glare: the caller must publish an accept
                    # so the lower-key partner connects (talk.tex MutualAutoAccept).
                    auto_accept = notif
            elif notif.is_accept:
                self._absorb_accept(notif)
            elif (
                self._phase is TalkPhase.CONNECTED
                and notif.nfrom_key != self._partner_key
            ):
                continue  # DrainForeignMessage / DrainForeignEnd — not the partner
            elif notif.is_end:
                if self._phase is TalkPhase.CONNECTED:
                    messages.append(notif)  # DrainEnd — the connected partner
                    ended = True
                # An end outside the connected phase is not a modeled reset
                # (talk.tex DrainEnd guards phase = tpConnected): drop it so a
                # forged end cannot cancel an outstanding outgoing invite.
            else:
                messages.append(notif)
        # Defer the reset until the whole batch drains: resetting mid-loop flips
        # phase CONNECTED→IDLE and disarms the foreign-frame guard for every
        # later frame, so a forged message trailing the partner's end would fall
        # through and surface.  drain_connected uses the same deferred-reset.
        if ended:
            self.reset()
        return AgentDrain(
            messages=tuple(messages),
            pending=self._pending.snapshot(),
            auto_accept=auto_accept,
        )

    def _absorb_invite(self, notif: TalkNotification, *, arrived: float) -> bool:
        """Record an invite, or complete a mutual handshake by auto-accept.

        notification.tex TalkInviteArrive records the invite; when we are the
        higher-keyed party in a mutual invite it is instead consumed into a
        live connection (TalkAccept), so it is not left pending to strand the
        marker after hangup.  Returns ``True`` when this frame auto-accepted a
        mutual glare, so the caller can publish the obligatory accept frame
        (talk.tex MutualAutoAccept); ``False`` when the invite was merely
        recorded.
        """
        if (
            self._phase is TalkPhase.INVITING
            and notif.nfrom_key == self._partner_key
            and self._my_key > self._partner_key
        ):
            self._phase = TalkPhase.CONNECTED
            self._pending.withdraw(notif.nfrom, notif.nfrom_key)
            self._owed_accept = notif
            return True
        self._pending.record(notif, arrived=arrived)
        return False

    def _absorb_accept(self, notif: TalkNotification) -> None:
        """Complete our outstanding invite when the invited session accepts.

        notification.tex TalkAccept: activity moves from ``talkPending`` to
        ``talkConnected``; the accepting session's own invite is consumed so it
        does not strand the marker, and a newer one from another of its user's
        sessions stays (talk.tex ``DrainAcceptWhileInviting``).
        """
        if self.accepted_by(notif):
            self._phase = TalkPhase.CONNECTED
            self._pending.withdraw(notif.nfrom, notif.nfrom_key)
        else:
            self._note_crossing(notif)

    def _note_crossing(self, notif: TalkNotification) -> None:
        """Remember the partner's accept seen while connected; see resume_invite."""
        if notif.is_accept and self._phase is TalkPhase.CONNECTED:
            self._crossed |= notif.nfrom_key == self._partner_key

    def expire_stale_invites(self, *, now: float | None = None) -> int:
        """Reap invites older than the TTL, drained or not; return the count.

        notification.tex ExpirePendingInvite: an invite whose monotonic age
        reaches ``PENDING_INVITE_TTL`` is removed.  It runs when invites are
        read or answered, never on a timer (DES-087).  The model
        holds every invite in ``talkPending`` from arrival, so the backstop must
        cover both the drained invites in ``_pending`` and an *undrained* invite
        still sitting in ``_queue`` — otherwise a never-drained invite (a
        crashed inviter that never sends ``ntWithdraw``, an idle-but-alive
        agent) strands the ``[TALK]`` marker forever, since the marker is lit by
        the queued frame.  A fresh invite (age below the bound) survives, the
        observable difference from ``ntWithdraw`` (immediate).  The caller
        re-derives the talk description after a non-zero return.
        """
        clock = time.monotonic() if now is None else now
        before = len(self._pending) + len(self._queue)
        self._pending.age_out(_EXPIRY, clock)
        self._queue = _EXPIRY.queued(self._queue, clock)
        return before - len(self._pending) - len(self._queue)

    def seconds_until_invite_expiry(self) -> float | None:
        """Seconds until the oldest held invite reaches its TTL, or ``None``.

        Negative once past it and not yet reaped.  Does not reap: the poller
        arms its one-shot wake from this so the ``[TALK]`` marker clears.
        """
        return _EXPIRY.seconds_left(
            self._pending.snapshot(), self._queue, time.monotonic()
        )

    # -- Local transitions (talk.tex Send*/Respond/End operations) --

    def begin_invite(
        self, *, partner: str, partner_tty: str, partner_key: str, opening: str = ""
    ) -> None:
        """Enter the inviting phase for a specific session (talk.tex SendInvite).

        *opening* is the line to send once the invite is accepted: an invite
        carries no text, so it waits here until the partner accepts.
        """
        self._opening.hold(opening)
        self._aim(TalkPhase.INVITING, partner, partner_tty, partner_key)

    def resume_invite(
        self, *, partner: str, partner_tty: str, partner_key: str
    ) -> bool:
        """Return to our invite after an accept of theirs connected nothing.

        A failed accept is the accept not having happened (talk.tex): our
        invite is still out on their side, so their accept of it must find us
        inviting.  It is the same invite, so the opening is not held anew; the
        accept gives its line back (:meth:`TalkOpening.give_back`).

        Their accept may already have come while ours was in flight, and found
        us connected, where a drain discards it.  Our invite then completes as
        that accept completes it once drained (talk.tex
        ``DrainAcceptWhileInviting``): the session is connected to them, their
        invite is consumed, and ``True`` says so, so the caller sends the first
        line their accept was owed.
        """
        crossed = self._crossed and self._partner_key == partner_key
        phase = TalkPhase.CONNECTED if crossed else TalkPhase.INVITING
        self._aim(phase, partner, partner_tty, partner_key)
        if crossed:
            self._pending.withdraw(partner, partner_key)
        return crossed

    def _aim(self, phase: TalkPhase, partner: str, tty: str, key: str) -> None:
        """Set the phase and the partner it is with; idle names this session.

        An accept that crossed ours belongs to the talk it crossed, so any
        change of phase or partner forgets it.
        """
        self._crossed = False
        self._phase = phase
        self._partner, self._partner_tty, self._partner_key = partner, tty, key

    def begin_connected(
        self, *, partner: str, partner_tty: str, partner_key: str
    ) -> None:
        """Enter the connected phase directly (talk.tex RespondToInvite).

        From idle this starts a new talk.  Otherwise the opening is left
        alone: an accept that answers their invite while ours is outstanding
        takes our invite's line first, to carry it or to give it up
        (:class:`~biff.commands._talk_accept.Acceptance`).
        """
        if self._phase is TalkPhase.IDLE:
            self._opening.start()
        self._aim(TalkPhase.CONNECTED, partner, partner_tty, partner_key)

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
    def opening(self) -> TalkOpening:
        """The opening line of this session's invite, held or awaiting report."""
        return self._opening

    def send_opening(self) -> Coroutine[object, object, None]:
        """Return a coroutine that sends this talk's held line to this partner."""
        key = self._partner_key
        return self._opening.send(lambda line: self.send_message(to_key=key, body=line))

    @property
    def owed_accept(self) -> TalkNotification | None:
        """The mutual invite whose accept is owed and not yet sent, if any.

        The lower-key partner connects only on our accept (talk.tex
        ``MutualAutoAccept``), so it stays owed through every refused or
        cut-off send until one goes out or the talk ends.  ``None`` when
        nothing is owed.
        """
        return self._owed_accept

    def accept_sent(self, owed: TalkNotification) -> None:
        """Record that the accept owed to *owed* went out.

        A talk that ended or was replaced while it was sending owes nothing
        now, and keeps whatever it owes instead.
        """
        if self._owed_accept is owed:
            self._owed_accept = None

    def requeue(self, notifs: Sequence[TalkNotification]) -> None:
        """Put frames a cut-off read drained back at the head of the queue.

        The read had taken them but never reported them, so the next read must.
        They are older than anything queued since, so at the queue bound they
        are the first dropped, as overflow drops the oldest.
        """
        now = time.monotonic()
        self._queue.extendleft(QueuedNotification(n, now) for n in reversed(notifs))
        while len(self._queue) > MAX_TALK_QUEUE:
            self._queue.popleft()
            self._dropped += 1

    def accepted_by(self, notif: TalkNotification) -> bool:
        """Whether *notif* accepts the invite this session has outstanding."""
        return (
            notif.is_accept
            and self._phase is TalkPhase.INVITING
            and notif.nfrom_key == self._partner_key
        )

    def absorb_idle_invites(self) -> None:
        """Move invites waiting in the queue into the pending set, while idle.

        An invite is held in the queue until a read drains it, so a ``talk`` to
        its sender, made before any read, must still find it: otherwise it would
        send a counter-invite instead of accepting.  Other frames keep their
        place.  A non-idle state leaves every frame for the drain, which knows
        how to complete a mutual invite.
        """
        if self._phase is not TalkPhase.IDLE:
            return
        kept: deque[QueuedNotification] = deque()
        for queued in self._queue:
            if queued.notif.is_invite:
                self._pending.record(queued.notif, arrived=queued.arrived)
            else:
                kept.append(queued)
        self._queue = kept

    def reset(self) -> None:
        """Return to idle, clearing the partner sentinels (talk.tex LocalEnd)."""
        self._opening.clear()
        self._owed_accept = None
        self._aim(TalkPhase.IDLE, self._my_user, self._my_tty, self._my_key)

    def set_tty_name(self, tty_name: str) -> None:
        """Update the display tty name used in outgoing notification frames."""
        self._my_tty_name = tty_name

    def rebind(self, *, tty: str, session_key: str) -> None:
        """Re-anchor an idle state to the session a caller has declared.

        The server learns its session on the first identified call, after
        this state was built.  Only an idle state can move: a live talk
        names its own key as the consent anchor, so re-keying it mid-talk
        would orphan the partner's frames.
        """
        if self._phase is not TalkPhase.IDLE:
            msg = f"cannot rebind a talk state that is not idle ({self._phase})"
            raise ValueError(msg)
        self._my_tty = tty
        self._my_key = session_key
        self._partner_tty = tty
        self._partner_key = session_key

    # -- Send (ephemeral core-NATS publish — talk.tex Send*/publish side effects) --

    async def send_invite(self, *, to_key: str, body: str = "") -> None:
        """Publish a session-scoped invite frame to the peer identity *to_key*."""
        await self._publish("invite", to_key, body)

    async def send_accept(self, *, to_key: str) -> None:
        """Publish a session-scoped accept frame to the peer identity *to_key*."""
        await self._publish("accept", to_key, "")

    async def send_message(self, *, to_key: str, body: str) -> None:
        """Publish a session-scoped message frame (body truncated to the limit)."""
        await self._publish("message", to_key, body)

    async def send_end(self, *, to_key: str) -> None:
        """Publish a session-scoped end (hangup) frame to the peer *to_key*."""
        await self._publish("end", to_key, "")

    async def send_withdraw(self, *, to_key: str) -> None:
        """Publish a session-scoped withdraw frame (ntWithdraw — cancel an invite).

        Sent when the inviter abandons an outstanding invite (talk_end while
        inviting).  The recipient drops the inviter's pending entry on receipt
        (notification.tex WithdrawArrive), so the marker reverts cleanly rather
        than waiting for the time-to-live sweep.
        """
        await self._publish("withdraw", to_key, "")

    async def _publish(self, ntype: str, to_key: str, body: str) -> None:
        """Publish one talk frame from this session to the peer *to_key*."""
        frame = TalkFrame(
            ntype=ntype,
            from_user=self._my_user,
            from_tty=self._my_tty_name,
            from_key=self._my_key,
            to_key=to_key,
            body=body,
        )
        await frame.publish(self._relay)

    def _drain_queued(self) -> list[QueuedNotification]:
        """Pop all queued notifications in FIFO order, keeping arrival stamps.

        Invite-recording drains (``drain_idle``, ``drain_for_agent``) need each
        frame's enqueue time to carry an invite's original TTL anchor into
        ``PendingInvite.arrived`` — so the pending window measures from arrival,
        not from drain.
        """
        drained = list(self._queue)
        self._queue.clear()
        return drained
