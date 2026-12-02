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
from biff.relay_errors import RELAY_ERRORS
from biff.talk_opening import TalkOpening
from biff.talk_types import MAX_BODY_LEN, TalkPhase

if TYPE_CHECKING:
    from biff.talk_state import TalkState
    from biff.talk_types import PendingInvite

logger = logging.getLogger(__name__)


@final
class Acceptance:
    """An accept made from one talk state, before that state connects."""

    LOST: ClassVar[str] = "⚠ Your first line may not have reached them"
    EARLIER: ClassVar[str] = (
        "⚠ A first line from an earlier talk may not have reached its partner"
    )

    __slots__ = (
        "_display",
        "_dropped",
        "_hold",
        "_message",
        "_talk",
        "_was_connected",
    )

    _talk: TalkState
    _display: str
    _message: str
    _dropped: str
    _hold: int
    _was_connected: bool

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
        held = talk.opening.take_held() if talk.phase is TalkPhase.INVITING else ""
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

    def _report_cut_off(self, lines: tuple[str, ...], *, earlier: bool) -> None:
        """Leave lines a cancellation cut off for the next read to name.

        *earlier* says their talk is over: decide it before any rollback,
        since a rollback itself ends the talk.
        """
        for line in lines:
            self._talk.opening.report_failed(line, earlier=earlier)

    async def publish(
        self, relay_key: str, consumed: PendingInvite | None
    ) -> CommandResult:
        """Publish the accept to *relay_key*, once the talk has connected.

        *consumed* is the invite the accept popped, restored on failure so a
        retry re-accepts.  ``None`` means it popped nothing.  An accept cut
        off by cancellation is rolled back like a refused one; its lines are
        left for the next read to name, and the cancellation propagates.
        """
        try:
            await self._talk.send_accept(to_key=relay_key)
        except RELAY_ERRORS:
            current = self._current  # a sent line is this talk's only while current
            undone = self._undo(consumed)
            went = self.went_note(self._talk) if current else ""
            return self._not_reached(went + self.lost_note(undone))
        except BaseException:
            earlier = not self._current
            self._report_cut_off(self._undo(consumed), earlier=earlier)
            logger.info("talk accept to %s cut off and rolled back", self._display)
            raise
        if not self._current:  # it ended meanwhile
            return await self._outlived(relay_key)
        return await self._connected(relay_key)

    def _undo(self, consumed: PendingInvite | None) -> tuple[str, ...]:
        """Undo a failed accept; return the first lines that never reached them.

        A talk that was live before the re-accept stays live, with its line
        still owed.  Otherwise roll back to idle so the session is not stranded
        in a phantom CONNECTED state, unless the talk already ended (or a new
        one began) while the accept was in flight.  The reset reports what the
        opening still held or was sending; the accept's own lines were taken
        out of the opening first, so each line appears once.
        """
        self._talk.restore_pending_invite(consumed)
        lost: tuple[str, ...] = ()
        if not self._was_connected and self._current:
            self._talk.reset()
            lost = self._talk.opening.take_failed()
        return lost + tuple(line for line in (self._dropped, self._first_line) if line)

    def _not_reached(self, notes: str) -> CommandResult:
        """Reply to an accept the relay refused."""
        after = (
            "you are still connected to them." if self._was_connected else "try again."
        )
        text = f"Could not reach {self._display} — accept not sent; {after}"
        return CommandResult(text=text + notes + self._unsent_note(), error=True)

    def _unsent_note(self) -> str:
        """Name a re-accept's ordinary line, which never left."""
        if not (self._was_connected and self._message):
            return ""
        return (
            f" ⚠ Your line was not sent; send it again: {visible_text(self._message)}"
        )

    async def _outlived(self, relay_key: str) -> CommandResult:
        """Reply to an accept that landed after its talk ended.

        The end frame went out before the accept, and a partner drops an end
        that arrives before it is connected: the accept then connects them.
        A second end frame frees them, unless a new talk with them began.
        """
        text = f"Accepted {self._display}, but the talk has since ended"
        talk = self._talk
        lost = tuple(line for line in (self._dropped, self._first_line) if line)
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
                self._report_cut_off(lost, earlier=True)
                raise
        notes = self.lost_note(lost) + self._unsent_note()
        return CommandResult(text=text + notes, error=bool(notes))

    async def _connected(self, relay_key: str) -> CommandResult:
        """Reply to an accept that reached the partner, sending its line.

        The line goes as an ordinary message, not through the opening: if the
        partner's accept already took our held line, that send settles and
        reports by itself, and this one must not report it again.
        """
        lines = [f"Connected to {self._display} — accepted their invite."]
        if self._dropped:
            dropped = visible_text(self._dropped)
            lines.append(f"Your invite's first line was not sent: {dropped}")
        error = False
        if self._message:
            try:
                await self._talk.send_message(to_key=relay_key, body=self._message)
            except RELAY_ERRORS as exc:
                logger.info("talk accept line not sent: %s", publish_failure(exc))
                error = True
                unsent = visible_text(self._message)
                lines.append(f"⚠ Your line did not reach them; send it again: {unsent}")
            except BaseException:
                cut = (self._dropped, self._first_line)
                self._report_cut_off(cut, earlier=not self._current)
                logger.info("talk accept line cut off: %s", self._message)
                raise
            else:
                lines.append(format_talk_echo("Sent:", self._message[:MAX_BODY_LEN]))
        lines.append("Use talk_read to see replies, talk_end to close.")
        return CommandResult(text="\n".join(lines), error=error)

    @staticmethod
    def went_note(talk: TalkState) -> str:
        """Name the first line that went before the talk ended, once."""
        went = talk.opening.take_sent()
        return f" Your first line went to them: {visible_text(went)}" if went else ""

    @classmethod
    def end_notes(cls, talk: TalkState) -> str:
        """Name the first lines an end leaves: the one that went, any that may not."""
        lost = cls.lost_note(talk.opening.take_failed())
        return cls.went_note(talk) + lost + cls.earlier_note(talk)

    @classmethod
    def earlier_note(cls, talk: TalkState) -> str:
        """Name, once, an earlier talk's lines that may not have reached it."""
        lines = talk.opening.take_earlier()
        return "".join(f" {cls.EARLIER}: {visible_text(line)}" for line in lines)

    @classmethod
    def lost_note(cls, lines: tuple[str, ...]) -> str:
        """Return a sentence for each first line that may not have reached them."""
        return "".join(f" {cls.LOST}: {visible_text(line)}" for line in lines)
