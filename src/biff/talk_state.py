"""Shared ephemeral talk state machine — one model, one drain.

Models ``docs/specs/talk.tex``: the two-phase handshake, the bounded
notification queue, session-scoped delivery, and the mutual-invite
tie-break.  The biffd daemon (for the CLI and the REPL) and the in-process MCP
server each compose a single mutable :class:`TalkState` into their (frozen)
session context and feed every NATS talk notification into
:meth:`TalkState.receive`.  Both read it with :meth:`TalkState.drain_for_agent`:
biffd returns the read to a client, the MCP server returns it through a tool and
fires a tool-list-changed push.

This module holds the state machine.  It composes the received frames'
queue, with its drop-oldest overflow (:class:`~biff.talk_queue.TalkQueue`),
and the session's outgoing lines (:class:`~biff.talk_lines.TalkLines`).

Talk is ephemeral (BSD ``talk``): notifications ride NATS core pub/sub
with no durable inbox.  A dropped notification is simply lost, exactly
as a BSD talk invite evaporates when the inviter leaves.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Self, final

from biff.invite_expiry import PENDING_INVITE_TTL, InviteExpiry
from biff.pending_invites import PendingInvites, Restoration
from biff.talk_frame import Handoff, TalkFrame
from biff.talk_lines import TalkLines
from biff.talk_queue import MAX_TALK_QUEUE, TalkQueue
from biff.talk_types import AgentDrain, TalkNotification, TalkPhase

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from biff.relay import Relay
    from biff.talk_outbox import Outgoing
    from biff.talk_types import PendingInvite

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
        "_lines",
        "_my_key",
        "_my_tty",
        "_my_tty_name",
        "_my_user",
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
    _queue: TalkQueue
    _lines: TalkLines
    # None is "no mutual-invite accept is owed", not a failure.
    _owed_accept: TalkNotification | None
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
        self._pending, self._queue = PendingInvites(), TalkQueue(MAX_TALK_QUEUE)
        self._lines = TalkLines(self._send_line)
        self._owed_accept, self._subscribed = None, False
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
        return self._queue.notifications(), self._pending.snapshot()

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
        return self._queue.invite_senders()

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
        self._queue.push(notif)  # ReceiveOverflow — drops the oldest when full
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
        return self._queue.take_dropped()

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
        return self._queue.withdraw(inviter, withdraw_key) or matched

    # -- Drain (talk.tex Drain* operations) --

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
        for q in self._queue.take_all():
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
        # through and surface.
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
            self._connect()
            self._pending.consume_session(notif.nfrom_key)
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
            self._connect()
            self._pending.consume_session(notif.nfrom_key)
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
        held = len(self._pending)
        self._pending.age_out(_EXPIRY, clock)
        return held - len(self._pending) + self._queue.expire(_EXPIRY, clock)

    def seconds_until_invite_expiry(self) -> float | None:
        """Seconds until the oldest held invite reaches its TTL, or ``None``.

        Negative once past it and not yet reaped.  Does not reap: the poller
        arms its one-shot wake from this so the ``[TALK]`` marker clears.
        """
        return self._queue.seconds_left(
            _EXPIRY, self._pending.snapshot(), time.monotonic()
        )

    # -- Local transitions (talk.tex Send*/Respond/End operations) --

    def begin_invite(
        self, *, partner: str, partner_tty: str, partner_key: str, opening: str = ""
    ) -> None:
        """Enter the inviting phase for a specific session (talk.tex SendInvite).

        The talk gets its own outbox.  *opening* is the line to send once the
        invite is accepted: an invite carries no text, so it waits in the
        outbox until the partner accepts.
        """
        self._lines.renew()
        self._aim(TalkPhase.INVITING, partner, partner_tty, partner_key)
        if opening:
            self.queue_line(opening)

    def resume_invite(
        self, *, partner: str, partner_tty: str, partner_key: str
    ) -> bool:
        """Return to our invite after an accept of theirs connected nothing.

        A failed accept is the accept not having happened (talk.tex): our
        invite is still out on their side, so their accept of it must find us
        inviting.  It is the same invite and the same talk, so its outbox, and
        every line waiting there, stays.

        Their accept may already have come while ours was in flight, and found
        us connected, where a drain discards it.  Our invite then completes as
        that accept completes it once drained (talk.tex
        ``DrainAcceptWhileInviting``): the session is connected to them, their
        invite is consumed, and ``True`` says so, so the caller sends the first
        lines their accept was owed.
        """
        crossed = self._crossed and self._partner_key == partner_key
        phase = TalkPhase.CONNECTED if crossed else TalkPhase.INVITING
        self._aim(phase, partner, partner_tty, partner_key)
        if crossed:
            self._pending.consume_session(partner_key)
        return crossed

    def _aim(self, phase: TalkPhase, partner: str, tty: str, key: str) -> None:
        """Set the phase and the partner it is with; idle names this session.

        An accept that crossed ours belongs to the talk it crossed, so any
        change of phase or partner forgets it.
        """
        self._crossed = False
        self._phase = phase
        self._partner, self._partner_tty, self._partner_key = partner, tty, key
        if phase is TalkPhase.CONNECTED:
            # Only an accept made while our invite is out checks sent lines.
            self._lines.outbox.forget_sent()

    def _connect(self) -> None:
        """Connect to the session we invited, which has just accepted."""
        self._aim(
            TalkPhase.CONNECTED, self._partner, self._partner_tty, self._partner_key
        )

    def begin_connected(
        self, *, partner: str, partner_tty: str, partner_key: str
    ) -> None:
        """Enter the connected phase directly (talk.tex RespondToInvite).

        From idle this starts a new talk, with its own outbox.  Otherwise it
        is the same talk: an accept that answers their invite while ours is
        outstanding keeps our invite's lines, to send them first.
        """
        if self._phase is TalkPhase.IDLE:
            self._lines.renew()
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
    def lines(self) -> TalkLines:
        """This session's outgoing lines: the current talk's outbox, and the reports."""
        return self._lines

    def queue_line(self, line: str) -> Outgoing:
        """Queue *line* for the current partner; a drain sends it in its turn."""
        return self._lines.outbox.add(
            line, partner=self.partner_display, key=self._partner_key
        )

    async def send_queued(self) -> None:
        """Send the current talk's waiting lines, while connected.

        Waits for a drain already under way, then sends what it left.
        """
        if self._phase is TalkPhase.CONNECTED:
            await self._lines.sending(self._is_connected)

    async def send_queued_if_free(self) -> None:
        """Send the waiting lines while connected, unless another drain is at it."""
        if self._phase is TalkPhase.CONNECTED:
            await self._lines.sending_if_free(self._is_connected)

    def _is_connected(self) -> bool:
        """Whether lines may go: asked again once a drain holds the send lock."""
        return self._phase is TalkPhase.CONNECTED

    async def _send_line(self, entry: Outgoing, handoff: Handoff) -> None:
        await self.send_message(to_key=entry.key, body=entry.line, handoff=handoff)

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
        """Give back frames a cut-off read took; see ``TalkQueue.requeue``."""
        self._queue.requeue(notifs)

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
        for queued in self._queue.take_invites():
            self._pending.record(queued.notif, arrived=queued.arrived)

    def reset(self) -> None:
        """Return to idle, clearing the partner sentinels (talk.tex LocalEnd).

        The talk's waiting lines are reported as not sent; a line in flight
        reports what its publish did.
        """
        self._lines.renew()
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
        self._aim(TalkPhase.IDLE, self._partner, tty, session_key)

    # -- Send (ephemeral core-NATS publish — talk.tex Send*/publish side effects) --

    async def send_invite(
        self, *, to_key: str, handoff: Handoff, body: str = ""
    ) -> None:
        """Publish a session-scoped invite frame to the peer identity *to_key*.

        *handoff* is marked once the frame reaches the connection.
        """
        await self._publish("invite", to_key, body, handoff)

    async def send_accept(self, *, to_key: str, handoff: Handoff) -> None:
        """Publish a session-scoped accept frame to the peer identity *to_key*.

        *handoff* is marked once the frame reaches the connection.
        """
        await self._publish("accept", to_key, "", handoff)

    async def send_message(self, *, to_key: str, body: str, handoff: Handoff) -> None:
        """Publish a session-scoped message frame (body truncated to the limit).

        *handoff* is marked once the frame reaches the connection.
        """
        await self._publish("message", to_key, body, handoff)

    async def send_end(self, *, to_key: str) -> None:
        """Publish a session-scoped end (hangup) frame to the peer *to_key*."""
        await self._publish("end", to_key, "", Handoff())

    async def send_withdraw(self, *, to_key: str) -> None:
        """Publish a session-scoped withdraw frame (ntWithdraw — cancel an invite).

        Sent when the inviter abandons an outstanding invite (talk_end while
        inviting).  The recipient drops the inviter's pending entry on receipt
        (notification.tex WithdrawArrive), so the marker reverts cleanly rather
        than waiting for the time-to-live sweep.
        """
        await self._publish("withdraw", to_key, "", Handoff())

    async def _publish(
        self, ntype: str, to_key: str, body: str, handoff: Handoff
    ) -> None:
        """Publish one talk frame from this session to the peer *to_key*.

        A frame whose caller never asks whether it left gets a fresh *handoff*.
        """
        frame = TalkFrame(
            ntype=ntype,
            from_user=self._my_user,
            from_tty=self._my_tty_name,
            from_key=self._my_key,
            to_key=to_key,
            body=body,
        )
        await frame.publish(self._relay, handoff)
