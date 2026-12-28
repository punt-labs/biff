"""How talk arrives on a terminal: the conversation lines, banners and hangup."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self, final

from biff.commands.safe_lines import SafeLines
from biff.wire._formatting import terminal_safe
from biff.wire.formatting import format_talk_end, format_talk_line
from biff.wire.line_notes import LineNotes

if TYPE_CHECKING:
    from biff.commands.repl_display import ReplDisplay
    from biff.wire.talk_reading import TalkReading
    from biff.wire.talk_wire import WireMessage
    from biff.wire.unreadable_reply import UnreadableReplyError

__all__ = ["TalkView"]

_YELLOW = "\033[1;33m"
_CYAN = "\033[36m"
_DIM = "\033[2m"
_RESET = "\033[0m"


@final
class TalkView:
    """Renders what ``talk_read`` returned in the who/read/wall ``▶`` idiom.

    A line in a live conversation is cyan; anything that reaches an idle
    prompt (an invite, a line from someone you are not talking to) is a yellow
    banner; a hangup is dim.  Every line honours the timestamp toggle.  An
    invite stays pending until answered, so each read lists it again: the view
    announces it once and forgets it when it is no longer pending.
    """

    __slots__ = ("_announced", "_display")

    _display: ReplDisplay
    _announced: set[tuple[str, str, str]]

    def __new__(cls, display: ReplDisplay) -> Self:
        """Create a view that stamps lines as *display* says."""
        self = super().__new__(cls)
        self._display = display
        self._announced = set()
        return self

    def conversation(self, messages: tuple[WireMessage, ...]) -> list[str]:
        """Render the lines of a live conversation, and its hangup."""
        stamp = self._display.stamp(datetime.now(UTC))
        lines: list[str] = []
        for message in messages:
            if message.kind == "end":
                lines.append(f"{_DIM}{format_talk_end(message.label)}{_RESET}")
            elif message.body:
                lines.extend(self._lines(message, _CYAN, stamp))
        return lines

    @staticmethod
    def dropped(reading: TalkReading) -> list[str]:
        """Say how many lines the full queue lost, when it lost any."""
        if not reading.dropped:
            return []
        return [
            f"{_DIM}{reading.dropped} talk lines were lost: the queue was full{_RESET}"
        ]

    @staticmethod
    def unreadable(error: UnreadableReplyError, *, reason_shown: bool = False) -> str:
        """Say that a talk reply could not be read, safe for a terminal.

        biffd took the talk off the session before it answered, so the text it
        sent beside the answer is shown here or nowhere; with none, its lines
        may be lost.  A reply that fails the same way again leaves out the
        reason, already shown (*reason_shown*), and keeps only what biffd took
        this time: empty when it took nothing.  biffd's "nothing to read" line
        and its standing line (who the talk is with) are not something it took,
        so they are never shown.
        """
        taken = "\n".join(
            line
            for line in error.taken.split("\n")
            if line != LineNotes.NO_ACTIVITY and not LineNotes.is_standing(line)
        ).strip("\n")
        if reason_shown:
            parts = [taken]
        elif error.taken:
            parts = [error.reason, taken]
        else:
            parts = [error.reason, "Talk lines biffd took may be lost."]
        return str(SafeLines("\n\n".join(part for part in parts if part)))

    @staticmethod
    def line_notes(reading: TalkReading) -> list[str]:
        """Say what became of each line *reading* reports, then what still waits.

        A line that went to the peer shown echoes as the transcript would have
        shown it typed; the rest are the notes every surface words the same way.
        """
        return LineNotes.for_terminal().for_reading(reading)

    def invites(self, reading: TalkReading) -> list[str]:
        """Render the invites not yet announced, one banner each."""
        stamp = self._display.stamp(datetime.now(UTC))
        self._announced &= {(i.sender, i.tty, i.key) for i in reading.invites}
        lines: list[str] = []
        for invite in reading.invites:
            seen = (invite.sender, invite.tty, invite.key)
            if seen in self._announced:
                continue
            self._announced.add(seen)
            how = (
                f"{terminal_safe(invite.accept)} to accept"
                if invite.accept
                else "its address is not one `talk` accepts: run who"
            )
            body = f"wants to talk — {how}"
            shown = format_talk_line(invite.label, body, stamp=stamp)
            lines.extend(f"{_YELLOW}{line}{_RESET}" for line in shown)
        return lines

    def banners(self, reading: TalkReading) -> list[str]:
        """Render what reached an idle prompt: invites, stray lines, line reports.

        The read took its line reports out of biffd, so they show here or
        nowhere.
        """
        stamp = self._display.stamp(datetime.now(UTC))
        stray = [
            line
            for message in reading.messages
            if message.kind == "message" and message.body
            for line in self._lines(message, _YELLOW, stamp)
        ]
        return [
            *self.dropped(reading),
            *self.invites(reading),
            *stray,
            *self.line_notes(reading),
        ]

    @staticmethod
    def _lines(message: WireMessage, colour: str, stamp: str) -> list[str]:
        shown = format_talk_line(message.label, message.body, stamp=stamp)
        return [f"{colour}{line}{_RESET}" for line in shown]
