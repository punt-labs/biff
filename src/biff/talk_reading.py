"""What one ``talk_read`` drains, and where a conversation stands."""

from __future__ import annotations

from typing import Literal, final

from biff.talk_wire import Wire, WireInvite, WireMessage

__all__ = ["TalkReading", "TalkStanding"]

type Phase = Literal["idle", "inviting", "connected"]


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
    that may not have reached them: the talk ended before it went, or its
    send was cut off or failed with an error that was not the relay's.
    ``opening_earlier`` names each first line of an earlier talk, one that
    ended before a read could report it, that may not have reached its partner;
    ``opening_earlier_sent`` names each such line that went to its partner.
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
    opening_failed: tuple[str, ...] = ()  # an older biffd sends none
    opening_earlier: tuple[str, ...] = ()  # an older biffd sends none
    opening_earlier_sent: tuple[str, ...] = ()  # an older biffd sends none
    unsent: tuple[str, ...] = ()  # an older biffd sends none
    opening_sending: bool = False  # an older biffd sends none
    dropped: int
    ready: bool
    phase: Phase
    peer: str

    @property
    def standing(self) -> TalkStanding:
        """Where the conversation stands after the read."""
        return TalkStanding(phase=self.phase, peer=self.peer)
