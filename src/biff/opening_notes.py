"""The sentences that tell a person what became of the first lines of a talk."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff._formatting import terminal_safe
from biff.formatting import visible_text

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.talk_opening import TalkOpening
    from biff.talk_reading import TalkReading

__all__ = ["OpeningNotes"]


@final
@dataclass(frozen=True, slots=True)
class OpeningNotes:
    """One wording for every surface that reports a first line.

    A surface chooses only how it marks a warning, how it makes a remote line
    safe to show, and where the person sees a line once it settles.  The
    sentences themselves are written here once, so the agent's ``talk_read``,
    the terminal and an end's notes never name the same fact two ways.
    """

    _mark: str
    _capital: bool
    _shows: str
    _safe: Callable[[str], str]

    @classmethod
    def for_agent(cls) -> Self:
        """Return the notes an agent reads in a tool's text."""
        return cls(
            _mark="⚠ ",
            _capital=True,
            _shows="talk_read reports when it does",
            _safe=visible_text,
        )

    @classmethod
    def for_terminal(cls) -> Self:
        """Return the notes a person reads in a terminal talk."""
        return cls(
            _mark="Warning: ",
            _capital=False,
            _shows="it shows here when it does",
            _safe=terminal_safe,
        )

    def went(self, line: str) -> str:
        """Say that the first *line* reached them."""
        return f"Your first line went to them: {self._safe(line)}"

    def owed(self) -> str:
        """Say that the first line is still on its way."""
        return f"Your first line has not reached them yet; {self._shows}."

    def lost(self, line: str, *, live: bool) -> str:
        """Warn that the first *line* may not have reached them.

        A resend is advised only while the talk is *live*: after it ends there
        is nowhere to send it.
        """
        advice = "; send it again if needed" if live else ""
        return self._warned(f"your first line may not have reached them{advice}", line)

    def not_sent(self, line: str) -> str:
        """Warn that the first *line* never went: its accept, or its talk, did not."""
        return self._warned("your first line was not sent", line)

    def earlier(self, line: str) -> str:
        """Warn that an earlier talk's first *line* may not have reached its partner."""
        return self._warned(
            "a first line from an earlier talk may not have reached its partner", line
        )

    def earlier_not_sent(self, line: str) -> str:
        """Warn that an earlier talk's first *line* was never sent to its partner."""
        return self._warned(
            "a first line from an earlier talk was not sent to its partner", line
        )

    def earlier_went(self, line: str) -> str:
        """Say that an earlier talk's first *line* reached its partner."""
        return (
            f"A first line from an earlier talk went to its partner: {self._safe(line)}"
        )

    def unsent(self, line: str) -> str:
        """Warn that a *line* typed into a live talk may not have been sent."""
        return self._warned("a line you typed may not have been sent", line)

    def lost_lines(self, lines: tuple[str, ...]) -> tuple[str, ...]:
        """Warn, per first line, that it may not have reached them.

        No note advises a resend: an accept or an end reply says itself whether
        the talk is still live.
        """
        return tuple(self.lost(line, live=False) for line in lines)

    def not_sent_lines(self, lines: tuple[str, ...]) -> tuple[str, ...]:
        """Warn, per first line, that it was never sent."""
        return tuple(self.not_sent(line) for line in lines)

    def went_from(self, opening: TalkOpening) -> tuple[str, ...]:
        """Name the first line that went before the talk ended, once."""
        went = opening.take_sent()
        return (self.went(went),) if went else ()

    def earlier_from(self, opening: TalkOpening) -> tuple[str, ...]:
        """Name, once, an earlier talk's first lines: lost ones, then ones that went."""
        return (
            *(self.earlier(line) for line in opening.take_earlier()),
            *(self.earlier_not_sent(line) for line in opening.take_earlier_unposted()),
            *(self.earlier_went(line) for line in opening.take_earlier_sent()),
        )

    def left_by_end(self, opening: TalkOpening) -> tuple[str, ...]:
        """Name the first lines an end leaves: the one that went, any that may not."""
        lost = self.lost_lines(opening.take_failed())
        unposted = self.not_sent_lines(opening.take_unposted())
        unsent = (self.unsent(line) for line in opening.take_unsent())
        went = self.went_from(opening)
        return (*went, *lost, *unposted, *unsent, *self.earlier_from(opening))

    def unsettled(self, reading: TalkReading) -> list[str]:
        """Return every note *reading* carries but the first line that went.

        A surface shows the line that went its own way (a sentence, or an echo
        in the transcript) and then these, in this order.
        """
        live = reading.phase == "connected"
        owed = (
            [self.owed()] if reading.opening_unsent or reading.opening_sending else []
        )
        return [
            *owed,
            *(self.lost(line, live=live) for line in reading.opening_failed),
            *(self.not_sent(line) for line in reading.opening_unposted),
            *(self.earlier(line) for line in reading.opening_earlier),
            *(self.earlier_not_sent(line) for line in reading.opening_earlier_unposted),
            *(self.earlier_went(line) for line in reading.opening_earlier_sent),
            *(self.unsent(line) for line in reading.unsent),
        ]

    def _warned(self, sentence: str, line: str) -> str:
        if self._capital:
            sentence = sentence[:1].upper() + sentence[1:]
        return f"{self._mark}{sentence}: {self._safe(line)}"
