"""One accept of a talk invite: publish it and word the reply.

The accept connects the talk before it publishes, so a reply has to know what
the talk looked like before (was it live already, was our own invite out) and
what it looks like after the publish returns (did the talk end, or a new one
begin, while the publish was in flight).  The talk's outbox is its identity:
a talk that ended has a closed outbox, and a new talk has another one.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.pending_invites import Restored
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.domain.talk_handoff import Handoff
from biff.wire.command_result import CommandResult
from biff.wire.line_notes import LineNotes
from biff.wire.talk_types import TalkPhase

if TYPE_CHECKING:
    from biff.daemon.domain.pending_invites import Restoration
    from biff.daemon.operations.talk_outbox import Outbox, Outgoing
    from biff.daemon.operations.talk_state import TalkState
    from biff.wire.talk_types import PendingInvite

logger = logging.getLogger(__name__)

_NOTES = LineNotes.for_agent()


@final
class Acceptance:
    """An accept made from one talk state, before that state connects."""

    __slots__ = (
        "_crossed",
        "_display",
        "_message",
        "_mine",
        "_ours",
        "_outbox",
        "_partner",
        "_talk",
        "_was_connected",
    )

    _talk: TalkState
    _display: str
    _message: str
    _ours: tuple[str, str, str] | None
    """Our invite outstanding when the accept began (partner, tty, key); None
    when the session was not inviting, so a failed accept has none to resume."""
    _outbox: Outbox
    _partner: str  # the partner's display, read when the accept publishes
    _mine: tuple[Outgoing, ...]
    _was_connected: bool
    _crossed: bool  # their accept of our invite connected a failed accept

    def __new__(cls, talk: TalkState, display: str, message: str) -> Self:
        """Note whether our own invite is out; build it before the talk connects."""
        self = super().__new__(cls)
        self._talk = talk
        self._display = display
        self._message = message
        inviting = talk.phase is TalkPhase.INVITING
        self._was_connected = talk.phase is TalkPhase.CONNECTED
        self._crossed = False
        self._ours = (
            (talk.peer.user, talk.peer.tty, talk.peer.key) if inviting else None
        )
        self._outbox = talk.lines.outbox
        self._partner = talk.peer.display
        self._mine = ()
        return self

    def _is_current(self) -> bool:
        """Whether the talk this accept belongs to is still the session's."""
        return self._talk.lines.outbox is self._outbox

    @staticmethod
    def reply(
        text: str, notes: tuple[str, ...], *, error: bool = False
    ) -> CommandResult:
        """Return *text* with *notes* after it; ``json_data`` lists the notes."""
        tail = "".join(f" {note}" for note in notes)
        return CommandResult(
            text=text + tail, json_data={"notes": list(notes)}, error=error
        )

    @staticmethod
    def joined_nothing(done: CommandResult) -> CommandResult:
        """Return *done*, saying it joined no talk, whatever the session's state."""
        data = {"notes": list(done.notes), "joined": False}
        return CommandResult(text=done.text, json_data=data, error=done.error)

    @staticmethod
    def busy(talk: TalkState) -> CommandResult:
        """Refuse a talk with someone else while *talk* is open with its partner."""
        return CommandResult(
            text=(
                f"Already in a talk with {talk.peer.display} — "
                "use talk_end (or 'end') first."
            ),
            error=True,
        )

    @staticmethod
    def settled(done: CommandResult, talk: TalkState, relay_key: str) -> CommandResult:
        """Return *done*, saying whether the session is now in *relay_key*'s talk.

        Read when the reply leaves, not from the reply's kind: a talk can end,
        or another begin, while an accept or a line is in flight, and an error
        (a line the relay refused) can leave the caller in the talk it
        addressed.  A client enters that conversation, and no other.  A reply
        that says it joined nothing (an accept that connected nothing, made
        while our own invite was out) stays so: that invite belongs to the call
        that sent it, perhaps in another terminal on this session.
        """
        joined = (
            not done.joined_nothing
            and talk.phase is not TalkPhase.IDLE
            and talk.peer.key == relay_key
        )
        data = {"notes": list(done.notes), "joined": joined}
        return CommandResult(text=done.text, json_data=data, error=done.error)

    async def publish(self, relay_key: str, consumed: PendingInvite) -> CommandResult:
        """Publish the accept to *relay_key*, once the talk has connected.

        The session's send lock is taken first, so the send our own invite has
        in flight finishes before the accept goes: that send drains every line
        waiting in the outbox, one typed while the accept waits included, and
        the accept follows the last of them.  The accept's line then joins
        this talk's outbox, addressed to this partner, after the lines our
        invite queued (both go, in that order; a line the same as one our
        invite has to send goes once).  A talk that
        ended while the accept waited for the lock gets no accept: its line is
        reported not sent.  *consumed* is the invite the accept popped,
        restored on a failure that left the talk unmade so a retry re-accepts;
        a cancellation before the lock is held rolls back the same way.  A
        report an end or a read took first is named there, not here; a
        cancellation leaves the rest to the next read and propagates.
        """
        talk = self._talk
        self._outbox = talk.lines.outbox
        self._partner = talk.peer.display
        held = False
        try:
            async with self._outbox.holding():
                held = True
                if not self._is_current():  # it ended while the accept waited
                    self._mine = self._queue_own(relay_key)
                    return self._ended_first(consumed)
                invites = self._outbox.waiting if self._ours is not None else ()
                self._mine = (*invites, *self._queue_own(relay_key))
                restoration = await self._publish_locked(relay_key, consumed)
        except BaseException as exc:
            if not held:
                logger.info(
                    "talk accept cut off and rolled back: %s", Handoff.failure(exc)
                )
                # Its line joins this talk's outbox, so the rollback reports it:
                # not sent when the talk closes, waiting when our invite resumes.
                self._mine = self._queue_own(relay_key)
                self._roll_back(consumed)
            raise
        if restoration is not None:
            return await self._failed(restoration)
        if not self._is_current():  # it ended meanwhile
            return await self._outlived(relay_key)
        return await self._connected()

    def _queue_own(self, relay_key: str) -> tuple[Outgoing, ...]:
        """Queue the accept's own line, unless our invite already queued it.

        It goes into this accept's outbox, addressed to this partner, whatever
        talk the session is in now: a closed outbox reports it not sent.
        """
        message = self._message
        if not message or (self._ours is not None and self._outbox.holds(message)):
            return ()
        return (self._outbox.add(message, partner=self._partner, key=relay_key),)

    def _roll_back(self, consumed: PendingInvite) -> None:
        """Return the session to where it was before an accept that never went."""
        self._talk.inbox.restore_pending_invite(consumed)
        self._undo()

    def _ended_first(self, consumed: PendingInvite) -> CommandResult:
        """Reply to an accept whose talk ended before it could be published.

        No accept went, so their invite is put back for a later accept.
        """
        gone = self._next_step(self._talk.inbox.restore_pending_invite(consumed))
        notes, _trouble = self._notes()
        text = (
            f"Accept of {self._display} not sent — the talk ended before it "
            f"went; {gone}"
        )
        return self.joined_nothing(self.reply(text, notes, error=True))

    async def _publish_locked(
        self, relay_key: str, consumed: PendingInvite
    ) -> Restoration | None:  # None: the accept went
        """Publish the accept, rolling the session back if it did not go.

        An accept cut off after it reached the connection may be with them,
        and connect them: the talk stays connected, its invite consumed, and
        its lines wait for the next drain.
        """
        handoff = Handoff()
        try:
            await self._talk.sender.send_accept(to_key=relay_key, handoff=handoff)
        except RELAY_ERRORS as exc:
            logger.info("talk accept not sent: %s", Handoff.failure(exc))
            restoration = self._talk.inbox.restore_pending_invite(consumed)
            self._crossed = self._undo()
            return restoration
        except BaseException as exc:
            failure = Handoff.failure(exc)
            if handoff.marked:
                logger.info("talk accept cut off, may have gone: %s", failure)
            else:
                logger.info("talk accept cut off and rolled back: %s", failure)
                self._roll_back(consumed)
            raise
        return None

    def _undo(self) -> bool:
        """Undo a failed accept; return whether their accept connected us anyway.

        A talk that was live before the re-accept stays live.  A talk that
        ended, or was replaced, while the accept was in flight is left alone.
        Otherwise the session returns to the state before the accept
        (talk.tex), so it is not stranded in a phantom CONNECTED state: idle,
        which reports the accept's line as not sent, or our own invite to
        them, still out on their side, whose outbox keeps every line for
        their accept.  Their accept of our invite may have crossed this one,
        and connected the talk after all; ``True`` says so.  Their invite is
        put back first, by the caller.
        """
        if self._was_connected or not self._is_current():
            return False
        if self._ours is not None:
            partner, tty, key = self._ours
            return self._talk.resume_invite(
                partner=partner, partner_tty=tty, partner_key=key
            )
        self._talk.reset()
        return False

    async def _failed(self, restoration: Restoration) -> CommandResult:
        """Reply to an accept the relay refused, sending what a live talk owes."""
        talk = self._talk
        joined = self._crossed
        gone = self._next_step(restoration)
        current = self._is_current()
        if current and talk.phase is TalkPhase.CONNECTED:
            await talk.send_queued()
        if joined:
            return self._joined_by_theirs(restoration)
        notes, _trouble = self._notes()
        if not self._was_connected:
            after = gone + self._resumed
        elif current:
            after = "you are still connected to them."
        else:
            after = "the talk has ended."
        text = f"Could not reach {self._display} — accept not sent; {after}"
        done = self.reply(text, notes, error=True)
        return done if self._was_connected else self.joined_nothing(done)

    def _joined_by_theirs(self, restoration: Restoration) -> CommandResult:
        """Reply to an accept that failed after their accept of our invite.

        Their accept connected the talk while ours was in flight, so the
        session is in it, and its lines went as their accept would have sent
        them.  A newer invite from another of their sessions is still there,
        and named; *restoration* says if one is.
        """
        said = (
            f"Connected to {self._display} — they accepted your invite; "
            "your accept of theirs did not reach them."
        )
        notes, trouble = self._notes()
        named = list(notes)
        if restoration.outcome is Restored.SUPERSEDED:
            named.append(self._next_step(restoration))
        return self._connected_reply([said], named, error=trouble)

    def _notes(self) -> tuple[tuple[str, ...], bool]:
        """Name what became of this accept's lines, and say if any is trouble.

        A line that settled is named by its report, taken here so no read
        names it again.  A line still waiting goes when they accept our
        invite, or with the next line or read of the live talk.
        """
        talk, mine = self._talk, self._mine
        reports = talk.lines.reports.take_for(mine)
        outbox = self._outbox
        left = [
            entry
            for entry in (outbox.in_flight, *outbox.waiting)
            if entry is not None and entry in mine
        ]
        inviting = talk.phase is TalkPhase.INVITING
        notes = (
            *_NOTES.of_all(reports),
            *(
                _NOTES.on_their_accept(entry.line, entry.partner)
                if inviting
                else _NOTES.waiting(entry.line, entry.partner)
                for entry in left
            ),
        )
        trouble = bool(left) or any(r.outcome != "sent" for r in reports)
        return notes, trouble

    def _next_step(self, restoration: Restoration) -> str:
        """Say what to do next, once the rollback has settled the session.

        A talk or an invite with another session refuses the newer invite's
        accept, so the advice then starts with talk_end.
        """
        talk = self._talk
        busy = talk.phase is not TalkPhase.IDLE and (
            talk.peer.key != restoration.listed.session_key
        )
        return restoration.next_step(busy=busy)

    @property
    def _resumed(self) -> str:
        """Say our invite is out again, after an accept that connected nothing."""
        talk = self._talk
        ours = self._ours
        if ours is None or talk.phase is not TalkPhase.INVITING:
            return ""
        return " Your invite to them is still out." if talk.peer.key == ours[2] else ""

    async def _outlived(self, relay_key: str) -> CommandResult:
        """Reply to an accept that landed after its talk ended.

        The end frame went out before the accept, and a partner drops an end
        that arrives before it is connected: the accept then connects them.
        A second end frame frees them, unless a new talk with them began.
        The ended talk's outbox reported its lines as not sent.
        """
        text = f"Accepted {self._display}, but the talk has since ended"
        talk = self._talk
        if talk.phase is not TalkPhase.IDLE and talk.peer.key == relay_key:
            text += "."
        else:
            try:
                await talk.sender.send_end(to_key=relay_key)
                text += "; told them it ended."
            except RELAY_ERRORS as exc:
                logger.info("talk end after accept failed: %s", Handoff.failure(exc))
                text += "; reaching them failed, so ask them to run talk_end."
        notes, _trouble = self._notes()
        return self.reply(text, notes, error=True)

    async def _connected(self) -> CommandResult:
        """Reply to an accept that reached the partner, sending the talk's lines."""
        await self._talk.send_queued()
        notes, trouble = self._notes()
        if not self._is_current():  # it ended while its lines went
            text = f"Accepted {self._display}, but the talk has since ended."
            return self.reply(text, notes, error=True)
        lines = [f"Connected to {self._display} — accepted their invite."]
        return self._connected_reply(lines, list(notes), error=trouble)

    @staticmethod
    def _connected_reply(
        lines: list[str], notes: list[str], *, error: bool
    ) -> CommandResult:
        """Join a connected accept's reply: what happened, its notes, what next."""
        text = [*lines, *notes, "Use talk_read to see replies, talk_end to close."]
        return CommandResult(
            text="\n".join(text),
            json_data={"notes": notes},
            error=error,
        )
