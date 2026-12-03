"""What one ``talk_read`` drains, and where a conversation stands."""

from __future__ import annotations

from typing import Final, Literal, Self, final

from pydantic import JsonValue, ValidationError

from biff.talk_wire import Wire, WireInvite, WireMessage
from biff.unreadable_reply import UnreadableReplyError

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
    ``opening`` is the invite's first line that went out since the last read,
    reported once; ``opening_unsent`` says one is still owed and the next read
    retries it.  ``opening_sending`` says a send is still under way, and a
    later read reports the line; ``opening_failed`` names each first line
    that may not have reached them: the talk ended while it was being sent,
    or its send was cut off or failed with an error that was not the relay's.
    ``opening_unposted`` names each first line that never left: the talk
    ended while it was still held, or the relay refused it.
    ``opening_earlier`` names each first line of an earlier talk, one that
    ended before a read could report it, that may not have reached its
    partner;
    ``opening_earlier_unposted`` names each such line that never left, and
    ``opening_earlier_sent`` each that went to its partner.
    ``unsent`` names each line typed into a live talk that a cancellation may
    have kept from leaving.
    ``dropped`` counts the frames the full queue lost since the last read.
    ``ready`` says the server has confirmed the subscription that delivers new
    frames; what is already held needs none.
    """

    lines: tuple[str, ...]
    messages: tuple[WireMessage, ...]
    invites: tuple[WireInvite, ...]
    ended: bool
    accept_published: bool
    opening: str
    opening_unsent: bool
    opening_failed: tuple[str, ...]
    opening_unposted: tuple[str, ...]
    opening_earlier: tuple[str, ...]
    opening_earlier_unposted: tuple[str, ...]
    opening_earlier_sent: tuple[str, ...]
    unsent: tuple[str, ...]
    opening_sending: bool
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

        A first line still owed or still being sent is where the talk stands,
        not news: a read reports it again until it settles.  Everything else
        the read drained is reported once, so a listen that saw it must return.
        """
        reports = (
            self.opening_failed,
            self.opening_unposted,
            self.opening_earlier,
            self.opening_earlier_unposted,
            self.opening_earlier_sent,
            self.unsent,
        )
        return (
            bool(self.lines)
            or self.ended
            or bool(self.opening)
            or any(reports)
            or self.dropped > 0
            or not self.accept_published
        )
