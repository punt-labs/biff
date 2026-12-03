"""One accept of a talk invite: publish it and word the reply.

The accept connects the talk before it publishes, so a reply has to know what
the talk looked like before (was it live already, did our own invite hold a
line) and what it looks like after the publish returns (did the talk end, or a
new one begin, while the publish was in flight).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.commands._result import CommandResult
from biff.commands._talk_relay import publish_failure
from biff.formatting import format_talk_echo, visible_text
from biff.opening_notes import OpeningNotes
from biff.pending_invites import Restored
from biff.relay_errors import RELAY_ERRORS
from biff.talk_opening import TalkOpening
from biff.talk_types import MAX_BODY_LEN, TalkPhase

if TYPE_CHECKING:
    from biff.pending_invites import Restoration
    from biff.talk_state import TalkState
    from biff.talk_types import PendingInvite

logger = logging.getLogger(__name__)

_NOTES = OpeningNotes.for_agent()


@final
class Acceptance:
    """An accept made from one talk state, before that state connects."""

    __slots__ = (
        "_display",
        "_dropped",
        "_held",
        "_hold",
        "_message",
        "_ours",
        "_talk",
        "_was_connected",
    )

    _talk: TalkState
    _display: str
    _message: str
    _held: str
    _dropped: str
    _hold: int
    _was_connected: bool
    _ours: tuple[str, str, str] | None
    """Our invite outstanding when the accept began (partner, tty, key); None
    when the session was not inviting, so a failed accept has none to resume."""

    def __new__(cls, talk: TalkState, display: str, message: str) -> Self:
        """Take our invite's line, if any; build it before the talk connects.

        When both sides invited each other, the accept carries our invite's
        held line unless the user gave a different one of their own: the
        accept then owns the held line, never sends it, and names it.
        """
        self = super().__new__(cls)
        self._talk = talk
        self._display = display
        self._was_connected = talk.phase is TalkPhase.CONNECTED
        inviting = talk.phase is TalkPhase.INVITING
        self._ours = (
            (talk.partner, talk.partner_tty, talk.partner_key) if inviting else None
        )
        held = talk.opening.take_held() if inviting else ""
        self._held = held
        replaced = bool(message) and not TalkOpening.same_line(held, message)
        self._dropped = held if replaced else ""
        self._message = message or held
        self._hold = talk.opening.hold_number  # changes if this talk ends
        return self

    @property
    def _current(self) -> bool:
        """Whether the talk this accept belongs to is still the session's."""
        return self._talk.opening.hold_number == self._hold

    @property
    def _first_line(self) -> str:
        """The accept's line when it opens the talk; a re-accept's is ordinary."""
        return "" if self._was_connected else self._message

    @property
    def _ordinary_line(self) -> str:
        """A re-accept's line: a message in a live talk, not a first line."""
        return self._message if self._was_connected else ""

    def _report_cut_off(self, lines: tuple[str, ...], *, earlier: bool) -> None:
        """Leave the lines a cancellation cut off for the next read to name.

        *earlier* says their talk is over: decide it before any rollback,
        since a rollback itself ends the talk.  A re-accept's own line is
        reported as a typed line that may not have been sent.
        """
        for line in lines:
            self._talk.opening.report_failed(line, earlier=earlier)
        self._talk.opening.report_unsent(self._ordinary_line)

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
                f"Already in a talk with {talk.partner_display} — "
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
            and talk.partner_key == relay_key
        )
        data = {"notes": list(done.notes), "joined": joined}
        return CommandResult(text=done.text, json_data=data, error=done.error)

    async def publish(self, relay_key: str, consumed: PendingInvite) -> CommandResult:
        """Publish the accept to *relay_key*, once the talk has connected.

        *consumed* is the invite the accept popped, restored on failure so a
        retry re-accepts.  An accept cut off by cancellation is rolled back like
        a refused one; its lines are left for the next read to name, and the
        cancellation propagates.
        """
        try:
            await self._talk.send_accept(to_key=relay_key)
        except RELAY_ERRORS:
            current = self._current  # a sent line is this talk's only while current
            gone = self._gone(self._talk.restore_pending_invite(consumed))
            lost, own, joined = self._undo()
            if joined:
                return await self._joined_by_theirs(own)
            went = self.went_notes(self._talk) if current else ()
            notes = (*went, *self.lost_notes(lost), *self.not_sent_notes(own))
            return self._not_reached(notes, current=current, gone=gone)
        except BaseException:
            earlier = not self._current
            self._talk.restore_pending_invite(consumed)
            lost, own, _ = self._undo()  # a cut-off publish may have gone
            self._report_cut_off((*lost, *own), earlier=earlier)
            logger.info("talk accept to %s cut off and rolled back", self._display)
            raise
        if not self._current:  # it ended meanwhile
            return await self._outlived(relay_key)
        return await self._connected(relay_key)

    @property
    def _own_lines(self) -> tuple[str, ...]:
        """The first lines only this accept would have sent: never sent if it failed."""
        return tuple(line for line in (self._dropped, self._first_line) if line)

    def _undo(self) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
        """Undo a failed accept; return the first lines it leaves unsent.

        The first tuple is what the opening held or was sending, which may have
        reached them; the second is the accept's own lines, which go only after
        the accept does.  The flag says their accept of our invite, which
        crossed this one, connected the talk after all.  Its invite is put back
        first, by the caller.  A talk that was live before the re-accept stays
        live, with its line still owed.  Otherwise the session returns to the
        state before the accept (talk.tex), so it is not stranded in a phantom
        CONNECTED state, unless
        the talk already ended (or a new one began) while the accept was in
        flight.  That state is idle, or our own invite to them, still out on
        their side: were we idle, their accept of it would be dropped and they
        would be connected to no one.  The invite gets its first line back, and
        its reports stay where they were, so only a line typed with the accept
        is left.  The accept's own lines were taken out of the opening first,
        so each line appears once.
        """
        if self._was_connected or not self._current:
            return (), self._own_lines, False
        if self._ours is not None:
            partner, tty, key = self._ours
            joined = self._talk.resume_invite(
                partner=partner, partner_tty=tty, partner_key=key
            )
            self._talk.opening.give_back(self._held)
            typed = self._message if self._dropped or not self._held else ""
            return (), ((typed,) if typed else ()), joined
        self._talk.reset()
        return self._talk.opening.take_failed(), self._own_lines, False

    async def _joined_by_theirs(self, own: tuple[str, ...]) -> CommandResult:
        """Reply to an accept that failed after their accept of our invite.

        Their accept connected the talk while ours was in flight, so the
        session is in it: our invite's first line, given back, goes now as
        their accept would have sent it, and reports itself at the next read.
        A line typed with the accept was never sent.
        """
        await self._talk.send_opening()
        said = (
            f"Connected to {self._display} — they accepted your invite; "
            "your accept of theirs did not reach them."
        )
        lines = [said]
        notes = list(self.not_sent_notes(own))
        return self._connected_reply(lines, notes, error=bool(notes))

    @property
    def _resumed(self) -> str:
        """Say our invite is out again, after an accept that connected nothing."""
        talk = self._talk
        ours = self._ours
        if ours is None or talk.phase is not TalkPhase.INVITING:
            return ""
        return (
            " Your invite to them is still out." if talk.partner_key == ours[2] else ""
        )

    _GONE: ClassVar[dict[Restored, str]] = {
        Restored.KEPT: "try again.",
        Restored.DROPPED: (
            "their invite was dropped from your full list of invites, "
            "so ask them to invite you again."
        ),
        Restored.EXPIRED: ("their invite expired, so ask them to invite you again."),
    }
    """What an accept that connected nothing says, by what became of its invite;
    a superseded invite is named by :meth:`_gone` itself."""

    @classmethod
    def _gone(cls, restoration: Restoration) -> str:
        """Say what to do next, given what became of the invite put back.

        A newer invite from another session of the same user is named by the
        command that accepts it: "try again" with the old address would send
        a new invite, and with the bare user would accept a session never
        answered.  The command comes only from
        :attr:`~biff.talk_types.PendingInvite.accept_command`, which prints no
        address outside the ``talk`` grammar: the newer invite's tty is the
        sender's text.  The newer invite is the one the put-back listed, never
        looked up again: it may age out in between.
        """
        if restoration.outcome is not Restored.SUPERSEDED:
            return cls._GONE[restoration.outcome]
        newer = restoration.listed
        said = f"{newer.user} invited you again from another session"
        command = newer.accept_command
        return f"{said}; {command} accepts that invite." if command else f"{said}."

    def _not_reached(
        self,
        notes: tuple[str, ...],
        *,
        current: bool,
        gone: str,
    ) -> CommandResult:
        """Reply to an accept the relay refused.

        *current* says its talk is live; *gone* says, for an accept that
        connected nothing, whether its invite is still there to accept and
        what to do if not.  Without it, "try again" would send a new invite.
        """
        if not self._was_connected:
            after = gone + self._resumed
        elif current:
            after = "you are still connected to them."
        else:
            after = "the talk has ended."
        text = f"Could not reach {self._display} — accept not sent; {after}"
        done = self.reply(
            text,
            (*notes, *self._unsent_notes(current=current)),
            error=True,
        )
        return done if self._was_connected else self.joined_nothing(done)

    def _unsent_notes(self, *, current: bool) -> tuple[str, ...]:
        """Name a re-accept's ordinary line, which never left.

        Sending it again makes sense only while its talk is still *current*.
        """
        if not self._ordinary_line:
            return ()
        again = "; send it again" if current else ""
        return (f"⚠ Your line was not sent{again}: {visible_text(self._message)}",)

    async def _outlived(self, relay_key: str) -> CommandResult:
        """Reply to an accept that landed after its talk ended.

        The end frame went out before the accept, and a partner drops an end
        that arrives before it is connected: the accept then connects them.
        A second end frame frees them, unless a new talk with them began.
        """
        text = f"Accepted {self._display}, but the talk has since ended"
        talk = self._talk
        own = self._own_lines  # the talk ended before any of them went
        if talk.phase is not TalkPhase.IDLE and talk.partner_key == relay_key:
            text += "."
        else:
            try:
                await talk.send_end(to_key=relay_key)
                text += "; told them it ended."
            except RELAY_ERRORS as exc:
                logger.info("talk end after accept failed: %s", publish_failure(exc))
                text += "; reaching them failed, so ask them to run talk_end."
            except BaseException:
                self._report_cut_off(own, earlier=True)
                raise
        notes = (*self.not_sent_notes(own), *self._unsent_notes(current=False))
        return self.reply(text, notes, error=bool(notes))

    async def _connected(self, relay_key: str) -> CommandResult:
        """Reply to an accept that reached the partner, sending its line.

        The line goes as an ordinary message, not through the opening: if the
        partner's accept already took our held line, that send settles and
        reports by itself, and this one must not report it again.
        """
        lines = [f"Connected to {self._display} — accepted their invite."]
        notes: list[str] = []
        if self._dropped:
            dropped = visible_text(self._dropped)
            notes.append(f"Your invite's first line was not sent: {dropped}")
        error = False
        if self._message:
            try:
                waits = await self._first_line_waits()
                # Checked first: a first line held after the await may belong
                # to a new talk with the same partner, not to this one.
                if not self._current:  # it ended while the first line went
                    return self._ended_unsent(notes)
                if waits:
                    unsent = visible_text(self._message)
                    notes.append(
                        "⚠ Your first line has not gone yet, so this line was "
                        f"not sent; send it again: {unsent}"
                    )
                    return self._connected_reply(lines, notes, error=True)
                await self._talk.send_message(to_key=relay_key, body=self._message)
            except RELAY_ERRORS as exc:
                logger.info("talk accept line not sent: %s", publish_failure(exc))
                if not self._current:
                    return self._ended_unsent(notes)
                error = True
                unsent = visible_text(self._message)
                notes.append(f"⚠ Your line did not reach them; send it again: {unsent}")
            except BaseException:
                cut = (self._dropped, self._first_line)
                self._report_cut_off(cut, earlier=not self._current)
                logger.info("talk accept line cut off: %s", self._message)
                raise
            else:
                lines.append(format_talk_echo("Sent:", self._message[:MAX_BODY_LEN]))
        return self._connected_reply(lines, notes, error=error)

    async def _first_line_waits(self) -> bool:
        """Send the first line a talk already live still owes; say if it waits.

        Only a re-accept made while connected can find one: an accept that
        connects the talk sends its line beside the opening, which reports
        itself.  A first line refused again, or still on its way from another
        call, would be overtaken by this accept's line.
        """
        if not self._was_connected:
            return False
        await self._talk.send_opening()
        opening = self._talk.opening
        return bool(opening.held or opening.sending)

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

    def _ended_unsent(self, notes: list[str]) -> CommandResult:
        """Reply to an accept whose line failed after its talk had ended.

        There is no talk to send it again in: a first line is named as one that
        may not have reached them, a re-accept's line as not sent.
        """
        text = f"Accepted {self._display}, but the talk has since ended."
        first = (self._first_line,) if self._first_line else ()
        named = (*notes, *self.lost_notes(first), *self._unsent_notes(current=False))
        return self.reply(text, named, error=True)

    @staticmethod
    def went_notes(talk: TalkState) -> tuple[str, ...]:
        """Name the first line that went before the talk ended, once."""
        went = talk.opening.take_sent()
        return (_NOTES.went(went),) if went else ()

    @classmethod
    def end_notes(cls, talk: TalkState) -> tuple[str, ...]:
        """Name the first lines an end leaves: the one that went, any that may not."""
        opening = talk.opening
        lost = cls.lost_notes(opening.take_failed())
        unsent = (_NOTES.unsent(line) for line in opening.take_unsent())
        return (*cls.went_notes(talk), *lost, *unsent, *cls.earlier_notes(talk))

    @staticmethod
    def earlier_notes(talk: TalkState) -> tuple[str, ...]:
        """Name, once, an earlier talk's first lines: lost ones, then ones that went."""
        opening = talk.opening
        return (
            *(_NOTES.earlier(line) for line in opening.take_earlier()),
            *(_NOTES.earlier_went(line) for line in opening.take_earlier_sent()),
        )

    @staticmethod
    def lost_notes(lines: tuple[str, ...]) -> tuple[str, ...]:
        """Return a sentence for each first line that may not have reached them.

        No note advises a resend: an accept or an end reply says itself whether
        the talk is still live.
        """
        return tuple(_NOTES.lost(line, live=False) for line in lines)

    @staticmethod
    def not_sent_notes(lines: tuple[str, ...]) -> tuple[str, ...]:
        """Return a sentence for each first line that was never sent."""
        return tuple(_NOTES.not_sent(line) for line in lines)
