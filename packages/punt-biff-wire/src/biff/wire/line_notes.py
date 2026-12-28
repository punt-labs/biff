"""The sentences that tell a person what became of each line they sent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.wire._formatting import terminal_safe
from biff.wire.formatting import visible_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from biff.wire.line_report import LineReport
    from biff.wire.talk_reading import TalkReading

__all__ = ["LineNotes"]


@final
@dataclass(frozen=True, slots=True)
class LineNotes:
    """One wording per line outcome, for every surface that reports a line.

    A surface chooses only how it marks a warning, how it makes remote text
    safe to show, where the person sees a waiting line once it goes, and
    whether a line that went to the peer it shows is echoed as typed.  Every
    note names the partner, so a line from an earlier talk is never mistaken
    for one in this talk, with one exception: the terminal echoes a line that
    went to the peer it is showing as ``you> <line>``, because the talk on
    screen already names that peer.
    """

    NO_ACTIVITY: ClassVar[str] = "No pending talk activity."
    _CONNECTED: ClassVar[str] = "In a talk with {peer}."
    _INVITED: ClassVar[str] = "Invited {peer}; waiting for them to accept."

    _mark: str
    _capital: bool
    _shows: str
    _settles: str
    _echo: bool
    _safe: Callable[[str], str]

    @classmethod
    def standing(cls, phase: str, peer: str) -> str:
        """Return the line that says who a talk in *phase* is with, or ``""``.

        A read that took nothing still ends with it, so an agent can tell a
        live talk from an invitation that waits.  It is state, not something
        biffd took off the session.
        """
        match phase:
            case "connected":
                return cls._CONNECTED.format(peer=peer)
            case "inviting":
                return cls._INVITED.format(peer=peer)
            case _:
                return ""

    @classmethod
    def is_standing(cls, line: str) -> bool:
        """Return whether *line* is a standing line rather than text biffd took."""
        return any(
            line.startswith(head) and line.endswith(tail)
            for head, tail in (
                tuple(cls._CONNECTED.split("{peer}")),
                tuple(cls._INVITED.split("{peer}")),
            )
        )

    @classmethod
    def for_agent(cls) -> Self:
        """Return the notes an agent reads in a tool's text."""
        return cls(
            _mark="⚠ ",
            _capital=True,
            _shows="talk_read reports when it does",
            _settles="talk_read reports what became of it",
            _echo=False,
            _safe=visible_text,
        )

    @classmethod
    def for_terminal(cls) -> Self:
        """Return the notes a person reads in a terminal talk."""
        return cls(
            _mark="Warning: ",
            _capital=False,
            _shows="it shows here when it does",
            _settles="it shows here once it settles",
            _echo=True,
            _safe=terminal_safe,
        )

    def of(self, report: LineReport) -> str:
        """Say what became of the line *report* names."""
        line, partner = self._safe(report.line), self._safe(report.partner)
        match report.outcome:
            case "sent":
                return f"Your line went to {partner}: {line}"
            case "not_sent":
                return self._warned(f"your line to {partner} was not sent", line)
            case "maybe_sent":
                return self._warned(
                    f"your line to {partner} may not have been sent", line
                )

    def of_all(self, reports: Iterable[LineReport]) -> tuple[str, ...]:
        """Say, per report, what became of its line."""
        return tuple(self.of(report) for report in reports)

    def waiting(self, line: str, partner: str) -> str:
        """Say that *line* to *partner* has not gone yet."""
        return (
            f"Your line to {self._safe(partner)} has not gone yet; "
            f"{self._shows}: {self._safe(line)}"
        )

    def on_their_accept(self, line: str, partner: str) -> str:
        """Say that *line* to *partner* waits for them to accept our invite."""
        return (
            f"Your line to {self._safe(partner)} goes when they accept: "
            f"{self._safe(line)}"
        )

    def on_its_way(self, line: str, partner: str) -> str:
        """Say that *line* to *partner* was being sent as its talk ended."""
        return (
            f"Your line to {self._safe(partner)} was on its way as the talk ended; "
            f"{self._settles}: {self._safe(line)}"
        )

    def for_reading(self, reading: TalkReading) -> list[str]:
        """Return every line note *reading* carries: reports, then waiting lines.

        A terminal echoes a line that went to the peer it is showing, as the
        transcript would have shown it typed.
        """
        notes = [
            f"you> {self._safe(report.line)}"
            if self._echoed(report, reading.peer)
            else self.of(report)
            for report in reading.reports
        ]
        notes.extend(self.waiting(line, reading.peer) for line in reading.waiting)
        return notes

    def _echoed(self, report: LineReport, peer: str) -> bool:
        """Whether *report* shows as typed: a line that went to the peer shown."""
        return self._echo and report.outcome == "sent" and report.partner == peer

    def _warned(self, sentence: str, line: str) -> str:
        if self._capital:
            sentence = sentence[:1].upper() + sentence[1:]
        return f"{self._mark}{sentence}: {line}"
