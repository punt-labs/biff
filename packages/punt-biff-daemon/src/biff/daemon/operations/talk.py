"""Shared talk orchestration — one kernel, two front-ends.

The MCP ``talk``/``talk_end`` tools and the REPL modal loop both drive the same
ephemeral :class:`~biff.daemon.operations.talk_state.TalkState`. Each state-changing
talk action
is an async function returning
:class:`~biff.wire.command_result.CommandResult`; the MCP tool wraps each call with
a ``refresh_talk`` description push, and the REPL wraps them in its interactive
prompt/plan/modal-loop shell (DES-022).

The functions never touch the MCP description cache or the REPL prompt — those
are front-end concerns.  They mutate the shared ``TalkState`` and publish
ephemeral core-NATS frames (a no-op on a non-NATS relay), returning the text and
error flag each front-end renders in its own idiom.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, Self, final

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.domain.talk_handoff import Handoff
from biff.daemon.operations._talk_accept import Acceptance
from biff.daemon.operations._talk_invite import Invitation
from biff.daemon.operations._talk_target import TalkTarget
from biff.wire.command_result import CommandResult
from biff.wire.formatting import format_talk_echo
from biff.wire.line_notes import LineNotes
from biff.wire.talk_types import TalkPhase
from biff.wire.tty import parse_address

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.operations.talk_outbox import Outbox, Outgoing
    from biff.daemon.operations.talk_state import TalkState
    from biff.wire.models import BiffConfig

logger = logging.getLogger(__name__)

_NOTES = LineNotes.for_agent()
_MAX_OUTSTANDING = 100


class TalkContext(Protocol):
    """The session context a talk action needs — CliContext and ServerState fit.

    Both front-end contexts compose a mutable ``TalkState`` and expose the relay,
    identity, and repo visibility a talk action reads.  Declaring the shape
    structurally (PY-TS-6) lets one kernel serve both without either importing
    the other's context class.  The members are read-only: both contexts are
    frozen dataclasses, so the Protocol must not demand settable attributes.
    """

    @property
    def talk(self) -> TalkState:
        """Return the held conversation state."""
        ...

    @property
    def relay(self) -> Relay:
        """Return the session relay."""
        ...

    @property
    def config(self) -> BiffConfig:
        """Return the session configuration."""
        ...

    @property
    def session_key(self) -> str:
        """Return the caller's composite routing key."""
        ...

    @property
    def visible_repos(self) -> frozenset[str]:
        """Return the repositories visible to the caller."""
        ...


async def accept_invite(
    ctx: TalkContext, target: TalkTarget, *, message: str
) -> CommandResult:
    """Accept the invite *target* answers, refusing if it would clobber a live talk.

    Accepting B's invite while CONNECTED to a *different* peer A (or INVITING a
    different peer) would overwrite the live connection with no end frame — the
    accept-path twin of the new-invite clobber.  The invited session's key is
    the target's *relay_key*; the same-partner cases (a mutual glare completing,
    or an idempotent re-accept of the current partner) share that key and pass.

    Raises:
        ValueError: *target* answers no invite.
    """
    user, relay_key, pending = target.user, target.relay_key, target.pending
    if pending is None:
        msg = f"{user} has no invite to accept."
        raise ValueError(msg)
    talk_state = ctx.talk
    if talk_state.phase is not TalkPhase.IDLE and talk_state.peer.key != relay_key:
        return Acceptance.busy(talk_state)
    # Consume, but keep the popped invite: a failed accept publish must restore
    # it so a retry re-accepts rather than sending a fresh outbound invite.
    consumed = talk_state.inbox.consume_pending_invite(user)
    if consumed is None:  # it aged out after the caller found it
        return CommandResult(
            text=f"{user}'s invite is gone, so ask them to invite you again.",
            error=True,
        )
    # Name the connected partner by the inviter's DISPLAY tty (``ttyN``), not the
    # session-key hex, so the connected hint reads ``talk user:ttyN`` — the
    # address ``/who`` shows and ``SessionAddress.talk_target`` matches.
    partner_tty = pending.tty or target.resolve_tty
    accept_display = f"{user}:{partner_tty}" if partner_tty else target.display
    acceptance = Acceptance(talk_state, accept_display, message)
    talk_state.begin_connected(
        partner=user, partner_tty=partner_tty, partner_key=relay_key
    )
    return await acceptance.publish(relay_key, consumed)


async def invite(
    ctx: TalkContext, target: TalkTarget, *, message: str
) -> CommandResult:
    """Start a fresh invite to the session *target* names from an idle session.

    :func:`talk` routes here only while idle, so a live talk is never
    abandoned without an end frame.  The invite carries no text: *message*, the
    opening line, waits in the talk's outbox and is sent as a normal line the
    moment the accept arrives.
    """
    talk_state = ctx.talk
    talk_state.begin_invite(
        partner=target.user,
        partner_tty=target.resolve_tty,
        partner_key=target.relay_key,
        opening=message,
    )
    return await Invitation(talk_state, target.display).send()


async def send_line(
    ctx: TalkContext, *, to_key: str, display: str, message: str
) -> CommandResult:
    """Send one message to the connected partner (best-effort core-NATS publish).

    The line joins the talk's outbox and goes after every line queued before
    it, so the partner reads them in order.  A line the relay refuses, or one
    queued behind it, stays queued and goes with the next line or read: the
    reply says so, and the caller must not send it again.  A talk that ends
    before the line goes takes it with it: a later talk, even with the same
    partner, is not the one it was typed into.  The line is claimed while it
    goes, so a read that sends it meanwhile leaves its report to this reply; a
    send cut off mid-publish leaves the report for the next read.
    An empty *message* is a caller error: there is nothing to send.

    Enforces its own precondition (PY-EH-1): the state must be CONNECTED to
    *to_key*.  Both callers already only reach here while connected (the
    dispatcher's connected-to-this-key branch, the REPL modal loop), but making the
    contract self-checking stops a future caller from silently publishing a
    stray frame while idle or inviting.
    """
    talk_state = ctx.talk
    if talk_state.phase is not TalkPhase.CONNECTED or talk_state.peer.key != to_key:
        return CommandResult(
            text=f"Not connected to {display} — nothing sent.",
            error=True,
        )
    if not message:
        return CommandResult(
            text=f"Already connected to {display}. Provide a message to send.",
            error=True,
        )
    outbox = talk_state.lines.outbox
    if len(outbox.waiting) + int(outbox.in_flight is not None) >= _MAX_OUTSTANDING:
        return CommandResult(
            text="Talk outbox full. This line was not queued. "
            "Use talk_read to retry earlier lines before sending this one.",
            error=True,
        )
    entry = talk_state.queue_line(message)
    reports = talk_state.lines.reports
    reports.claim((entry,))
    try:
        await talk_state.send_queued()
        return _line_reply(talk_state, entry, display)
    finally:
        reports.release((entry,))


def _line_reply(talk_state: TalkState, entry: Outgoing, display: str) -> CommandResult:
    """Say what became of *entry*, taking its report; a waiting line has none."""
    reports = talk_state.lines.reports.take_for((entry,))
    if not reports and talk_state.phase is TalkPhase.INVITING:
        # An accept that failed returned the session to its own invite.
        return CommandResult(
            text=(
                f"Your accept of {display} did not go, so your line waits and "
                "goes when they accept your invite; do not send it again."
            ),
            error=True,
        )
    if not reports:
        return CommandResult(
            text=(
                f"Could not reach {display} — your line waits and goes before "
                "your next one, or with talk_read; do not send it again."
            ),
            error=True,
        )
    report = reports[0]
    if report.outcome == "sent":
        return CommandResult(text=format_talk_echo(f"Sent to {display}:", entry.line))
    if report.outcome == "not_sent":  # only a talk that ended keeps a line back
        return CommandResult(
            text=f"Your talk with {display} ended, so this message was not sent.",
            error=True,
        )
    return CommandResult(text=_NOTES.of(report), error=True)


@final
class _TypedLine:
    """A line typed into a live talk: it goes there or nowhere, never as an invite.

    The address it was typed to is matched against the partner the session is
    connected to, by the name and display tty it connected with, not looked up
    in presence again: a partner who renamed their tty or whose presence lapsed
    is still the one talking, and a lookup that missed would refuse a line into
    a live talk.  Once a read took the talk's end the session is idle, and the
    line is refused rather than sent as a new invite or as an accept.
    """

    __slots__ = ("_ctx",)

    _ctx: TalkContext

    def __new__(cls, ctx: TalkContext) -> Self:
        """Type lines into *ctx*'s talk."""
        self = super().__new__(cls)
        self._ctx = ctx
        return self

    async def send(self, to: str, message: str) -> CommandResult:
        """Send *message* into the live talk with *to*, or refuse it and say why."""
        talk_state = self._ctx.talk
        partner, partner_tty = talk_state.peer.user, talk_state.peer.tty
        try:
            user, tty = parse_address(to)
        except ValueError as exc:
            return CommandResult(text=str(exc), error=True)
        if talk_state.phase is not TalkPhase.CONNECTED:
            return CommandResult(
                text=f"Your talk with {to} ended, so this line was not sent.",
                error=True,
            )
        if user != partner or tty not in (None, partner_tty):
            return CommandResult(
                text=f"You are talking with {partner}:{partner_tty}, not {to}, so "
                "this line was not sent.",
                error=True,
            )
        key = talk_state.peer.key
        done = await send_line(
            self._ctx, to_key=key, display=f"{partner}:{partner_tty}", message=message
        )
        return Acceptance.settled(done, talk_state, key)


@final
class TalkEnding:
    """A talk end that has told the partner, and replies only when asked.

    An abandoned invite withdraws (``ntWithdraw``); a live conversation hangs up
    (``end``).  The local reset happens *before* and *regardless of* the
    publish: the frame is a best-effort core-NATS publish, and a wedged or
    reconnecting relay must never strand the local session in a phantom talk
    state.  A lost *withdraw* still clears the invitee via the pending-invite
    TTL sweep (notification.tex ExpirePendingInvite), but a lost *end* has no
    such recovery: the sweep reaps pending invites only, never a CONNECTED
    session, so the reply names the real per-phase outcome.

    The reports the end leaves are taken by :meth:`reply`, which awaits
    nothing: a caller that awaits more after :meth:`begin` replies last, so a
    cancellation in between leaves the reports for the next read.
    """

    __slots__ = (
        "_display",
        "_ended",
        "_partner",
        "_reached",
        "_was_idle",
        "_was_inviting",
    )

    _partner: str
    _display: str
    _was_idle: bool
    _was_inviting: bool
    _reached: bool
    _ended: Outbox  # the ended talk's outbox, closed: it sends no new line

    @classmethod
    async def begin(cls, ctx: TalkContext) -> Self:
        """End *ctx*'s talk or withdraw its invite, telling the partner."""
        self = super().__new__(cls)
        talk_state = ctx.talk
        self._partner = talk_state.peer.user
        self._display = talk_state.peer.display
        self._was_idle = talk_state.phase is TalkPhase.IDLE
        self._was_inviting = talk_state.phase is TalkPhase.INVITING
        self._ended = talk_state.lines.outbox
        self._reached = self._was_idle or await end_talk(ctx)
        return self

    def reply(self, talk_state: TalkState) -> CommandResult:
        """Return the end's reply, taking the reports it names; awaits nothing.

        The notes name every line report, and a line of the ended talk still on
        its way: the ended outbox is closed, so a line it has in flight now is
        the one it had as the talk ended, and its report is not yet recorded.
        """
        if self._was_idle:
            return CommandResult(text="No active talk session.")
        notes = _NOTES.of_all(talk_state.lines.reports.take())
        if (flying := self._ended.in_flight) is not None:
            notes = (*notes, _NOTES.on_its_way(flying.line, flying.partner))
        partner = self._partner
        if self._reached:
            text = (
                f"Invite to {self._display} withdrawn."
                if self._was_inviting
                else f"Talk session with {partner} ended."
            )
            return Acceptance.reply(text, notes)
        # The local session ended, but the peer was not notified: an error, so
        # library and CLI callers see a non-zero outcome, as for the other
        # publish failures.
        text = (
            f"Talk invite to {self._display} withdrawn locally; "
            "their pending invite times out in ~5 min."
            if self._was_inviting
            else f"Talk session with {partner} ended locally, but reaching them "
            "failed — they may not know the talk ended; send nothing further "
            "or ask them to run talk_end."
        )
        return Acceptance.reply(text, notes, error=True)


async def end_talk(ctx: TalkContext) -> bool:
    """End the talk or withdraw the invite; return whether the peer was told.

    The local reset comes first, so the session is idle whatever the relay
    does.  The reports the reset leaves are not taken: a caller with someone
    to tell takes them, and otherwise the next read names them.
    """
    talk_state = ctx.talk
    partner_key = talk_state.peer.key
    was_inviting = talk_state.phase is TalkPhase.INVITING
    talk_state.reset()
    # The publish is a no-op on a non-NATS relay (``TalkFrame.publish`` guards
    # the transport), so it is issued unconditionally — no relay-type gate here.
    try:
        if was_inviting:
            await talk_state.sender.send_withdraw(to_key=partner_key)
            # The peer may have accepted already, with its accept still unread
            # here: it is connected then, and only an end frame frees it.
        await talk_state.sender.send_end(to_key=partner_key)
    except RELAY_ERRORS as exc:
        # INFO, not WARNING: the CLI raises the stderr handler to WARNING,
        # so a WARNING here would dump this best-effort-publish traceback
        # into the interactive REPL.
        logger.info(
            "talk %s failed: %s",
            "withdraw" if was_inviting else "hangup",
            Handoff.failure(exc),
        )
        return False
    return True


async def publish_auto_accept(ctx: TalkContext, *, to_key: str) -> bool:
    """Publish the accept a mutual-invite glare owes; retry once before giving up.

    On simultaneous mutual invites the ``keyBelow`` tie-break makes the higher key
    auto-accept and publish an accept; the lower-key partner connects ONLY on
    receiving that frame (talk.tex ``MutualAutoAccept`` — no symmetric fallback),
    so a dropped accept strands the partner and silently discards our subsequent
    messages on their side.  Retry once before giving up.  Returns whether the
    accept was published.
    """
    for attempt in (1, 2):
        try:
            await ctx.talk.sender.send_accept(to_key=to_key, handoff=Handoff())
        except RELAY_ERRORS as exc:
            # INFO, not WARNING: the CLI floors stderr at WARNING, so a WARNING
            # here would dump this best-effort-publish traceback into the REPL.
            logger.info(
                "talk auto-accept failed (attempt=%d/2): %s",
                attempt,
                Handoff.failure(exc),
            )
        else:
            return True
    return False


async def talk(
    ctx: TalkContext, to: str, message: str, *, line: bool = False
) -> CommandResult:
    """Accept an invite, send a message while connected, or start an invite.

    The single non-interactive dispatcher the MCP ``talk`` tool calls.  It peeks a
    pending invite from *to*'s user (resolving against the inviter's session when
    one exists), then routes to :func:`accept_invite`, :func:`send_line`, or
    :func:`invite`.  A supersession during the resolve await is refused rather
    than accepted against the stale key.

    A *line* is typed into a live talk with *to* and is only ever sent there
    (:class:`_TypedLine`).
    """
    if line:
        return await _TypedLine(ctx).send(to, message)
    talk_state = ctx.talk
    talk_state.absorb_idle_invites()
    try:
        target = await TalkTarget.resolve(ctx, to)
    except ValueError as exc:
        return CommandResult(text=str(exc), error=True)
    relay_key, display = target.relay_key, target.display
    if target.invite_changed(ctx):
        return CommandResult(
            text=f"{target.user}'s invite changed while connecting — try talk again.",
            error=True,
        )
    if target.pending is not None:
        done = await accept_invite(ctx, target, message=message)
    elif talk_state.phase is TalkPhase.CONNECTED and talk_state.peer.key == relay_key:
        done = await send_line(ctx, to_key=relay_key, display=display, message=message)
    elif talk_state.phase is not TalkPhase.IDLE:
        # Refused, so it joins nothing: an invite to this same peer belongs to
        # the call that sent it, perhaps in another terminal on this session.
        return Acceptance.busy(talk_state)
    else:
        done = await invite(ctx, target, message=message)
    return Acceptance.settled(done, talk_state, relay_key)
