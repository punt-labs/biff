"""Shared talk orchestration — one kernel, two front-ends.

The MCP ``talk``/``talk_end`` tools and the REPL modal loop both drive the same
ephemeral :class:`~biff.talk_state.TalkState`. Each state-changing talk action
is an async function returning
:class:`~biff.commands._result.CommandResult`; the MCP tool wraps each call with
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

from biff.commands._result import CommandResult
from biff.commands._talk_accept import Acceptance
from biff.commands._talk_relay import publish_failure
from biff.commands._talk_target import TalkTarget
from biff.formatting import format_talk_echo
from biff.opening_notes import OpeningNotes
from biff.relay_errors import RELAY_ERRORS
from biff.talk_types import MAX_BODY_LEN, TalkPhase
from biff.tty import parse_address

if TYPE_CHECKING:
    from biff.models import BiffConfig
    from biff.relay import Relay
    from biff.talk_state import TalkState
    from biff.talk_types import PendingInvite

logger = logging.getLogger(__name__)

_NOTES = OpeningNotes.for_agent()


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
    ctx: TalkContext,
    *,
    user: str,
    pending: PendingInvite,
    relay_key: str,
    display: str,
    resolve_tty: str,
    message: str,
) -> CommandResult:
    """Accept a pending invite, refusing if it would clobber a live talk.

    Accepting B's invite while CONNECTED to a *different* peer A (or INVITING a
    different peer) would overwrite the live connection with no end frame — the
    accept-path twin of the new-invite clobber.  The invited session's key is
    *relay_key*; the same-partner cases (a mutual glare completing, or an
    idempotent re-accept of the current partner) share that key and pass.
    """
    talk_state = ctx.talk
    if talk_state.phase is not TalkPhase.IDLE and talk_state.partner_key != relay_key:
        return Acceptance.busy(talk_state)
    # Consume, but keep the popped invite: a failed accept publish must restore
    # it so a retry re-accepts rather than sending a fresh outbound invite.
    consumed = talk_state.consume_pending_invite(user)
    if consumed is None:  # it aged out after the caller found it
        return CommandResult(
            text=f"{user}'s invite is gone, so ask them to invite you again.",
            error=True,
        )
    # Name the connected partner by the inviter's DISPLAY tty (``ttyN``), not the
    # session-key hex, so the connected hint reads ``talk user:ttyN`` — the
    # address ``/who`` shows and ``SessionAddress.talk_target`` matches.
    partner_tty = pending.tty or resolve_tty
    accept_display = f"{user}:{partner_tty}" if partner_tty else display
    acceptance = Acceptance(talk_state, accept_display, message)
    talk_state.begin_connected(
        partner=user, partner_tty=partner_tty, partner_key=relay_key
    )
    return await acceptance.publish(relay_key, consumed)


async def invite(
    ctx: TalkContext,
    *,
    user: str,
    relay_key: str,
    display: str,
    resolve_tty: str,
    message: str,
) -> CommandResult:
    """Start a fresh invite to *user* from an idle session.

    :func:`talk` routes here only while idle, so a live talk is never
    abandoned without an end frame.  The invite carries no text: *message*, the
    opening line, waits in the talk state and is sent as a normal line the moment
    the accept arrives (:func:`send_opening`).
    """
    talk_state = ctx.talk
    talk_state.begin_invite(
        partner=user, partner_tty=resolve_tty, partner_key=relay_key, opening=message
    )
    try:
        await talk_state.send_invite(to_key=relay_key)
    except RELAY_ERRORS:
        # The invite publish failed transiently; roll the phase back to idle so
        # the session is not stranded in a phantom INVITING state with no peer.
        talk_state.reset()
        return Acceptance.reply(
            f"Could not reach {display} — invite not sent; try again.",
            _NOTES.left_by_end(talk_state.opening),
            error=True,
        )
    after = (
        "Your first line goes to them when they accept; talk_read shows replies."
        if talk_state.opening.held
        else "When they accept, talk_read shows replies."
    )
    return Acceptance.reply(
        f"Invite sent to {display}. {after}", _NOTES.earlier_from(talk_state.opening)
    )


async def send_line(
    ctx: TalkContext, *, to_key: str, display: str, message: str
) -> CommandResult:
    """Send one message to the connected partner (best-effort core-NATS publish).

    A failed publish leaves the connection intact — core NATS is best-effort, not
    a teardown — and returns an actionable "not sent" notice rather than raising.
    A first line still owed is sent first; while the relay refuses it, or
    while another call is still sending it, the typed line is refused too, so
    the partner never reads them out of order.  A talk that ends while its
    first line is sent takes the typed line with it: a later talk, even with
    the same partner, is not the one it was typed into.
    An empty *message* is a caller error: there is nothing to send.

    Enforces its own precondition (PY-EH-1): the state must be CONNECTED to
    *to_key*.  Both callers already only reach here while connected (the
    dispatcher's connected-to-this-key branch, the REPL modal loop), but making the
    contract self-checking stops a future caller from silently publishing a
    stray frame while idle or inviting.
    """
    talk_state = ctx.talk
    if talk_state.phase is not TalkPhase.CONNECTED or talk_state.partner_key != to_key:
        return CommandResult(
            text=f"Not connected to {display} — nothing sent.",
            error=True,
        )
    if not message:
        return CommandResult(
            text=f"Already connected to {display}. Provide a message to send.",
            error=True,
        )
    try:
        # The first line goes before anything typed after it: one the relay
        # refused is still held, one another call is sending may yet be refused
        # and held again, and while either holds, nothing typed may overtake it.
        hold = talk_state.opening.hold_number  # changes if this talk ends
        await send_opening(ctx)
        opening = talk_state.opening
        if opening.hold_number != hold:
            return CommandResult(
                text=(f"Your talk with {display} ended, so this message was not sent."),
                error=True,
            )
        if opening.sending:
            return CommandResult(
                text=(
                    f"Your first line to {display} is still on its way, so this "
                    "message was not sent; try again."
                ),
                error=True,
            )
        if opening.held:
            return CommandResult(
                text=(
                    f"Could not reach {display} — your first line has not gone "
                    "yet, so this message was not sent; try again."
                ),
                error=True,
            )
        await ctx.talk.send_message(to_key=to_key, body=message)
    except RELAY_ERRORS as exc:
        logger.info("talk send failed: %s", publish_failure(exc))
        return CommandResult(
            text=f"Could not reach {display} — message not sent; try again.",
            error=True,
        )
    except BaseException:
        # Cut off mid-publish: the relay may have queued it, or not.  No reply
        # will name it, so the next read does.
        talk_state.opening.report_unsent(message)
        raise
    return CommandResult(
        text=format_talk_echo(f"Sent to {display}:", message[:MAX_BODY_LEN]),
    )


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
        partner, partner_tty = talk_state.partner, talk_state.partner_tty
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
        key = talk_state.partner_key
        done = await send_line(
            self._ctx, to_key=key, display=f"{partner}:{partner_tty}", message=message
        )
        return Acceptance.settled(done, talk_state, key)


async def send_opening(ctx: TalkContext) -> None:
    """Send the opening line still owed, while connected.

    The accept normally sends it as it arrives; a read sends it when that send
    failed, or when the read itself completes a mutual invite.  The line that
    went is reported by ``ctx.talk.opening.take_sent``; a line still owed shows
    in ``ctx.talk.opening.held``.
    """
    talk_state = ctx.talk
    if talk_state.phase is TalkPhase.CONNECTED:
        await talk_state.send_opening()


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

    __slots__ = ("_display", "_partner", "_reached", "_was_idle", "_was_inviting")

    _partner: str
    _display: str
    _was_idle: bool
    _was_inviting: bool
    _reached: bool

    @classmethod
    async def begin(cls, ctx: TalkContext) -> Self:
        """End *ctx*'s talk or withdraw its invite, telling the partner."""
        self = super().__new__(cls)
        talk_state = ctx.talk
        self._partner = talk_state.partner
        self._display = talk_state.partner_display
        self._was_idle = talk_state.phase is TalkPhase.IDLE
        self._was_inviting = talk_state.phase is TalkPhase.INVITING
        self._reached = self._was_idle or await end_talk(ctx)
        return self

    def reply(self, talk_state: TalkState) -> CommandResult:
        """Return the end's reply, taking the reports it names; awaits nothing."""
        if self._was_idle:
            return CommandResult(text="No active talk session.")
        notes = _NOTES.left_by_end(talk_state.opening)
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
    partner_key = talk_state.partner_key
    was_inviting = talk_state.phase is TalkPhase.INVITING
    talk_state.reset()
    # The publish is a no-op on a non-NATS relay (``TalkState._publish`` guards
    # the transport), so it is issued unconditionally — no relay-type gate here.
    try:
        if was_inviting:
            await talk_state.send_withdraw(to_key=partner_key)
            # The peer may have accepted already, with its accept still unread
            # here: it is connected then, and only an end frame frees it.
        await talk_state.send_end(to_key=partner_key)
    except RELAY_ERRORS as exc:
        # INFO, not WARNING: the CLI raises the stderr handler to WARNING,
        # so a WARNING here would dump this best-effort-publish traceback
        # into the interactive REPL.
        logger.info(
            "talk %s failed: %s",
            "withdraw" if was_inviting else "hangup",
            publish_failure(exc),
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
            await ctx.talk.send_accept(to_key=to_key)
        except RELAY_ERRORS as exc:
            # INFO, not WARNING: the CLI floors stderr at WARNING, so a WARNING
            # here would dump this best-effort-publish traceback into the REPL.
            logger.info(
                "talk auto-accept failed (attempt=%d/2): %s",
                attempt,
                publish_failure(exc),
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
        done = await accept_invite(
            ctx,
            user=target.user,
            pending=target.pending,
            relay_key=relay_key,
            display=display,
            resolve_tty=target.resolve_tty,
            message=message,
        )
    elif (
        talk_state.phase is TalkPhase.CONNECTED and talk_state.partner_key == relay_key
    ):
        done = await send_line(ctx, to_key=relay_key, display=display, message=message)
    elif talk_state.phase is not TalkPhase.IDLE:
        # Refused, so it joins nothing: an invite to this same peer belongs to
        # the call that sent it, perhaps in another terminal on this session.
        return Acceptance.busy(talk_state)
    else:
        done = await invite(
            ctx,
            user=target.user,
            relay_key=relay_key,
            display=display,
            resolve_tty=target.resolve_tty,
            message=message,
        )
    return Acceptance.settled(done, talk_state, relay_key)
