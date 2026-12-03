"""What ``talk`` did on the client's side, and why a read was refused."""

from __future__ import annotations

from typing import ClassVar, Self, final

from pydantic import ValidationError

from biff.cli_daemon_wire import WireResult
from biff.talk_reading import Phase, TalkStanding
from biff.talk_wire import Wire
from biff.unreadable_reply import UnreadableReplyError

__all__ = ["TalkEnded", "TalkOutcome", "TalkUnavailableError"]


class TalkUnavailableError(ConnectionError):
    """biffd refused to read talk: the session's relay carries none."""


class _TalkReply(Wire):
    """A talk reply: the words to show, and the notes listed apart.

    biffd sends every field a subclass declares, so a reply missing one is refused.
    """

    _UNREADABLE: ClassVar[str] = (
        "biffd sent a talk reply this biff cannot read; run: biff daemon restart"
    )

    text: str
    error: bool
    notes: tuple[str, ...]

    @classmethod
    def of(cls, wire: WireResult) -> Self:
        """Return the reply *wire* describes.

        Raises:
            UnreadableReplyError: The reply lacks a field, or one is not its
                type; the message carries biffd's text, which holds the
                first-line reports biffd took and cannot give again.
        """
        if not isinstance(wire.data, dict):
            raise cls._refused(wire)
        try:
            return cls.model_validate(
                {**wire.data, "text": wire.text, "error": wire.error}
            )
        except ValidationError as exc:
            raise cls._refused(wire) from exc

    @classmethod
    def _refused(cls, wire: WireResult) -> UnreadableReplyError:
        """Name the refusal, followed by the text biffd sent with it."""
        taken = f"\n\n{wire.text}" if wire.text else ""
        return UnreadableReplyError(f"{cls._UNREADABLE}{taken}")


@final
class TalkOutcome(_TalkReply):
    """What ``talk`` did, and where the conversation stands."""

    phase: Phase
    peer: str
    joined: bool
    """Whether the call left the caller in the talk it addressed, even on error."""

    @property
    def standing(self) -> TalkStanding:
        """Where the conversation stands after the call."""
        return TalkStanding(phase=self.phase, peer=self.peer)


@final
class TalkEnded(_TalkReply):
    """What ``talk_end`` did."""

    _UNREADABLE: ClassVar[str] = (
        "biffd sent a talk end this biff cannot read; run: biff daemon restart"
    )
