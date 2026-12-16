"""Shared ephemeral talk state machine — one model, one drain.

Models ``docs/specs/talk.tex``: the two-phase handshake, the bounded
notification queue, session-scoped delivery, and the mutual-invite
tie-break.  The biffd daemon (for the CLI, the REPL and ``biff mcp``) composes a
single mutable :class:`TalkState` into each (frozen) session context and feeds
every NATS talk notification into :meth:`TalkState.receive`.  A read is
:meth:`TalkState.drain_for_agent`, and biffd returns it to the client.

This module holds the state machine.  It composes the received frames'
inbox of received frames and pending invites
(:class:`~biff.daemon.operations.talk_inbox.TalkInbox`)
and the session's outgoing lines
(:class:`~biff.daemon.operations.talk_lines.TalkLines`).

Talk is ephemeral (BSD ``talk``): notifications ride NATS core pub/sub
with no durable inbox.  A dropped notification is simply lost, exactly
as a BSD talk invite evaporates when the inviter leaves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.talk_peer import TalkPeer
from biff.daemon.operations.talk_inbox import TalkInbox
from biff.daemon.operations.talk_lines import TalkLines
from biff.daemon.operations.talk_sender import TalkSender
from biff.daemon.operations.talk_subscription import TalkSubscription
from biff.wire.talk_types import AgentDrain, TalkNotification, TalkPhase

if TYPE_CHECKING:
    from collections.abc import Mapping

    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.operations.talk_outbox import Outgoing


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
        "_inbox",
        "_lines",
        "_my_key",
        "_my_tty",
        "_my_user",
        "_peer",
        "_phase",
        "_sender",
        "_subscription",
    )

    _sender: TalkSender
    _my_user: str
    _my_tty: str
    _my_key: str
    _phase: TalkPhase
    _peer: TalkPeer
    _inbox: TalkInbox
    _lines: TalkLines
    _subscription: TalkSubscription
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
        self._my_user, self._my_tty, self._my_key = user, tty, session_key
        self._sender = TalkSender(relay, user=user, tty_name=tty_name, key=session_key)
        self._aim(TalkPhase.IDLE, user, tty, session_key)
        self._inbox = TalkInbox()
        self._lines = TalkLines(self._sender.send_line)
        self._subscription = TalkSubscription()
        return self

    # -- Read-only state --

    @property
    def phase(self) -> TalkPhase:
        """The current talk phase."""
        return self._phase

    @property
    def peer(self) -> TalkPeer:
        """The partner's user, tty and session key; this session's own when idle.

        The tty names the connected partner's session so the connected hint
        reads ``talk user:tty`` (session-scoped, DES-043) rather than a bare
        ``user`` that fails resolution when the partner has several sessions.
        The key is the accept consent anchor (DES-043).
        """
        return self._peer

    @property
    def inbox(self) -> TalkInbox:
        """The frames and invites this session has received and not answered."""
        return self._inbox

    @property
    def subscription(self) -> TalkSubscription:
        """Whether the server holds the subscription that feeds this state."""
        return self._subscription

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
        diverted *before* the session filter, reports as news (returns
        ``True``), but is *never* enqueued, so a ``/write`` mail body cannot
        surface as a phantom talk message.  On overflow, drops the oldest to
        retain the newest ``MAX_TALK_QUEUE`` (drop-oldest).  Returns ``True``
        when the caller should announce the arrival (a real frame was enqueued,
        or a wake poke was accepted).
        """
        notif = TalkNotification.from_payload(raw)
        if notif.nfrom_key == self._my_key:
            return False  # ReceiveSelfEcho
        if notif.is_wake_poke:
            return True  # mail/wall poke — diverted before the session filter
        if notif.nto != self._my_key:
            return False  # ReceiveNotForSession — every modeled frame is scoped
        if notif.is_withdraw:
            return self._inbox.withdraw(notif.nfrom, notif.nfrom_key)  # WithdrawArrive
        self._note_crossing(notif)
        self._inbox.queue.push(notif)  # ReceiveOverflow — drops the oldest when full
        return True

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
        self._inbox.expire_stale_invites()
        messages: list[TalkNotification] = []
        ended = False
        auto_accept: TalkNotification | None = None
        for q in self._inbox.queue.take_all():
            notif = q.notif
            if notif.is_invite:
                if self._absorb_invite(notif, arrived=q.arrived):
                    # Higher-key mutual glare: the caller must publish an accept
                    # so the lower-key partner connects (talk.tex MutualAutoAccept).
                    auto_accept = notif
            elif notif.is_accept:
                self._absorb_accept(notif)
            elif (
                self._phase is TalkPhase.CONNECTED and notif.nfrom_key != self._peer.key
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
            pending=self._inbox.pending.snapshot(),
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
            and notif.nfrom_key == self._peer.key
            and self._my_key > self._peer.key
        ):
            self._connect()
            self._inbox.pending.consume_session(notif.nfrom_key)
            self._inbox.owe_accept(notif)
            return True
        self._inbox.pending.record(notif, arrived=arrived)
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
            self._inbox.pending.consume_session(notif.nfrom_key)
        else:
            self._note_crossing(notif)

    def _note_crossing(self, notif: TalkNotification) -> None:
        """Remember the partner's accept seen while connected; see resume_invite."""
        if notif.is_accept and self._phase is TalkPhase.CONNECTED:
            self._crossed |= notif.nfrom_key == self._peer.key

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
        crossed = self._crossed and self._peer.key == partner_key
        phase = TalkPhase.CONNECTED if crossed else TalkPhase.INVITING
        self._aim(phase, partner, partner_tty, partner_key)
        if crossed:
            self._inbox.pending.consume_session(partner_key)
        return crossed

    def _aim(self, phase: TalkPhase, partner: str, tty: str, key: str) -> None:
        """Set the phase and the partner it is with; idle names this session.

        An accept that crossed ours belongs to the talk it crossed, so any
        change of phase or partner forgets it.
        """
        self._crossed = False
        self._phase = phase
        self._peer = TalkPeer(partner, tty, key)

    def _connect(self) -> None:
        """Connect to the session we invited, which has just accepted."""
        self._aim(TalkPhase.CONNECTED, self._peer.user, self._peer.tty, self._peer.key)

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

    @property
    def lines(self) -> TalkLines:
        """This session's outgoing lines: the current talk's outbox, and the reports."""
        return self._lines

    def queue_line(self, line: str) -> Outgoing:
        """Queue *line* for the current partner; a drain sends it in its turn."""
        return self._lines.outbox.add(
            line, partner=self._peer.display, key=self._peer.key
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

    def accepted_by(self, notif: TalkNotification) -> bool:
        """Whether *notif* accepts the invite this session has outstanding."""
        return (
            notif.is_accept
            and self._phase is TalkPhase.INVITING
            and notif.nfrom_key == self._peer.key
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
        self._inbox.absorb_invites()

    def reset(self) -> None:
        """Return to idle, clearing the partner sentinels (talk.tex LocalEnd).

        The talk's waiting lines are reported as not sent; a line in flight
        reports what its publish did.
        """
        self._lines.renew()
        self._inbox.forgive_accept()
        self._aim(TalkPhase.IDLE, self._my_user, self._my_tty, self._my_key)

    @property
    def sender(self) -> TalkSender:
        """The sender of this session's talk frames."""
        return self._sender
