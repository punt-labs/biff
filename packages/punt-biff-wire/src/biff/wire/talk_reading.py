"""What one ``talk_read`` drains, and where a conversation stands."""

from __future__ import annotations

from typing import Final, Literal, Self, final

from pydantic import JsonValue, ValidationError

from biff.wire.line_report import LineReport
from biff.wire.talk_wire import Wire, WireInvite, WireMessage
from biff.wire.unreadable_reply import UnreadableReplyError

__all__ = ["TalkReading", "TalkStanding"]

type Phase = Literal["idle", "inviting", "connected"]

_UNREADABLE: Final = (
    "biffd sent a talk reading this biff cannot read; run: biff daemon restart"
)


@final
class TalkStanding(Wire):
    """Where a conversation stands: its phase, and with whom unless idle."""

    phase: Phase
    peer: str


@final
class TalkReading(Wire):
    """What one ``talk_read`` drained.

    ``lines`` is the text of the read, one entry per line, for a reader that
    draws nothing itself; ``messages`` and ``invites`` hold the same facts as
    fields.  ``ended`` is true when the partner hung up during the read.
    ``reports`` says, once, what became of each line this session sent or
    meant to send, its partner named in each; ``waiting`` names the lines of
    the live talk not yet gone, which a later read reports.
    ``dropped`` counts the frames the full queue lost since the last read.
    ``ready`` says the server has confirmed the subscription that delivers new
    frames; what is already held needs none.
    """

    lines: tuple[str, ...]
    messages: tuple[WireMessage, ...]
    invites: tuple[WireInvite, ...]
    ended: bool
    accept_published: bool
    reports: tuple[LineReport, ...]
    waiting: tuple[str, ...]
    dropped: int
    ready: bool
    phase: Phase
    peer: str

    @classmethod
    def parse(cls, raw: JsonValue, text: str) -> Self:
        """Return the reading biffd sent as *raw*, with *text* as its rendering.

        Raises:
            UnreadableReplyError: *raw* lacks a field biffd always sends, or one
                is not its type; the message carries *text*, which holds the
                lines biffd took and cannot give again.
        """
        try:
            return cls.model_validate(raw)
        except ValidationError as exc:
            raise UnreadableReplyError.carrying(_UNREADABLE, text) from exc

    @property
    def has_news(self) -> bool:
        """Whether the read took anything off the talk that its reader must see.

        A line still waiting is where the talk stands, not news: a read names it
        again until it goes.  Everything else the read drained is reported
        once, so a listen that saw it must return.
        """
        return (
            bool(self.lines)
            or self.ended
            or bool(self.reports)
            or self.dropped > 0
            or not self.accept_published
        )
