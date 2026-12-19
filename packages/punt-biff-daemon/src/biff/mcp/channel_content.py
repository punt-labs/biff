"""What a channel event says: fixed templates, no bodies, short senders (DES-087).

An event is one line in the model's context: the tool to call and, for a wall
or a talk invite, who sent it.  The body stays behind that tool call.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Self

from biff.wire.session_routing import ID_RE

MAX_EVENT_LENGTH = 200
MAX_SENDER_USER_LENGTH = 39

# The action, then the sender: the client shows about 70 characters of one line,
# so only a long sender may be cut.
_WALL = "Call wall: new wall from {}."
_INVITE = "Call talk_read: talk invite from {}."
_ANONYMOUS = "a teammate"


class EventKind(StrEnum):
    """The kinds of arrival a channel event announces; also the ``meta`` kind."""

    MAIL = "mail"
    WALL = "wall"
    TALK_INVITE = "talk_invite"
    TALK_MESSAGE = "talk_message"


class CheckKind(StrEnum):
    """The kind of the one event that is not an arrival: ``biff doctor``'s check."""

    CHANNEL_CHECK = "channel_check"


@dataclass(frozen=True, slots=True)
class Sender:
    """A sender as the model sees it: a ``user:tty`` address, kept short."""

    text: str

    @classmethod
    def claimed(cls, user: str, tty: str) -> Self:
        """Label a ``user:tty``, or an anonymous teammate.

        The address is shown only when each part fully matches ``ID_RE`` and the
        user is at most 39 characters, so no control or escape text reaches the
        model's line.
        """
        is_plain = (
            ID_RE.fullmatch(user) is not None
            and ID_RE.fullmatch(tty) is not None
            and len(user) <= MAX_SENDER_USER_LENGTH
        )
        if not is_plain:
            return cls(_ANONYMOUS)
        return cls(f"{user}:{tty}")

    @classmethod
    def anonymous(cls) -> Self:
        """Return the sender used when the address cannot be shown."""
        return cls(_ANONYMOUS)

    def __str__(self) -> str:
        """Return the label that goes into an event."""
        return self.text


@dataclass(frozen=True, slots=True)
class ChannelEvent:
    """One ``notifications/claude/channel`` payload: text and a closed ``meta``."""

    kind: EventKind | CheckKind
    content: str
    count: int | None = None

    @property
    def meta(self) -> dict[str, str]:
        """The closed ``meta`` set: ``kind``, and ``count`` for mail."""
        meta = {"kind": self.kind.value}
        if self.count is not None:
            meta["count"] = str(self.count)
        return meta

    @classmethod
    def channel_check(cls, token: str) -> Self:
        """Ask the model to acknowledge with *token*; sent only for a doctor check."""
        text = (
            f"biff channel check. Call channel_ack with token {token}. "
            "Do not reply to the user."
        )
        return cls(CheckKind.CHANNEL_CHECK, text)

    @classmethod
    def mail(cls, count: int) -> Self:
        """Announce the *count* messages unread now (not the new ones); no sender."""
        noun = "message" if count == 1 else "messages"
        text = f"Call read_messages: {count} unread biff {noun}."
        return cls(EventKind.MAIL, text, count)

    @classmethod
    def wall(cls, sender: Sender) -> Self:
        """Announce a new wall from *sender*."""
        return cls(EventKind.WALL, _fit(_WALL, sender))

    @classmethod
    def talk_invite(cls, sender: Sender) -> Self:
        """Announce an invite to talk from *sender*."""
        return cls(EventKind.TALK_INVITE, _fit(_INVITE, sender))

    @classmethod
    def talk_message(cls) -> Self:
        """Announce a message from the connected partner; names no sender."""
        text = "Call talk_read: new message from your talk partner."
        return cls(EventKind.TALK_MESSAGE, text)


def _fit(template: str, sender: Sender) -> str:
    """Fill *template* with *sender*, or with no address if that is too long."""
    text = template.format(sender)
    if len(text) <= MAX_EVENT_LENGTH:
        return text
    return template.format(Sender.anonymous())
