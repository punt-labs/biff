"""What biffd's ``arrivals`` reply says: the snapshot, and where one is shown."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol, Self, cast, final

from pydantic import ValidationError

from biff.formatting import terminal_safe
from biff.models import WallPost

__all__ = ["ArrivalsSnapshot", "SnapshotHub", "SnapshotSink"]

logger = logging.getLogger(__name__)

_MAX_COUNT = 10**9
_MAX_TEXT = 200  # characters of a plan or a name that are kept
_MAX_INVITES = 100  # biffd queues no more talk frames than this
_WALL_TOLD: set[str] = set()  # the unreadable-wall causes already said


class SnapshotSink(Protocol):
    """Where each snapshot biffd answers goes, to be shown."""

    def ticket(self) -> int:
        """Return the number of a request about to be made."""
        ...

    async def show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        """Show *snapshot*, unless one asked for after *ticket* was shown."""
        ...

    def open(self) -> None:
        """Draw again: the session is followed."""
        ...

    def close(self) -> None:
        """Draw nothing more, and stop what would draw later."""
        ...


@final
@dataclass(frozen=True, slots=True)
class ArrivalsSnapshot:
    """The reply to biffd's ``arrivals``: what is true of the session now."""

    mark: int
    unread: int
    wall: WallPost | None
    invites: tuple[tuple[str, str], ...]
    talk_pending: int
    talk_lines: int
    mesg_on: bool
    plan: str
    phase: str
    partner: str
    partner_tty: str
    tty_name: str
    # The user biffd named the session as: the name teammates address it by,
    # which the status line shows rather than the one this process resolved.
    user: str

    @classmethod
    def of(cls, data: dict[str, object]) -> Self:
        """Return the snapshot *data*, the reply's ``data``, describes.

        Every field is checked for its type, never coerced: the string ``"false"``
        is not a mesg, and a count is a number no larger than ``_MAX_COUNT``.  Text
        that reaches a description or the status file is cleaned of terminal
        escapes and bounded.

        Raises:
            ValueError: *data* is not an ``arrivals`` reply.
        """
        try:
            return cls(
                mark=cls._position("mark", data["mark"]),
                unread=cls._count("unread", data["unread"]),
                wall=cls._wall(data["wall"]),
                invites=cls._invites(data["invites"]),
                talk_pending=cls._count("talk_pending", data["talk_pending"]),
                talk_lines=cls._count("talk_lines", data["talk_lines"]),
                mesg_on=cls._flag("mesg", data["mesg"]),
                plan=cls._text("plan", data["plan"]),
                phase=cls._text("phase", data["phase"]),
                partner=cls._text("partner", data["partner"]),
                partner_tty=cls._text("partner_tty", data["partner_tty"]),
                tty_name=cls._text("tty_name", data["tty_name"]),
                # An older biffd omits the user; "" means the caller falls back.
                user=cls._text("user", data["user"]) if "user" in data else "",
            )
        except KeyError as exc:
            msg = f"an arrivals reply this client cannot read: {exc.args[0]} is missing"
            raise ValueError(msg) from exc
        except (TypeError, ValueError) as exc:
            msg = f"an arrivals reply this client cannot read: {exc}"
            raise ValueError(msg) from exc

    @staticmethod
    def _position(name: str, raw: object) -> int:
        """Return a place in a stream: any whole number from 0, as large as it is."""
        if type(raw) is not int or raw < 0:
            msg = f"{name} is not a whole number from 0"
            raise TypeError(msg)
        return raw

    @staticmethod
    def _count(name: str, raw: object) -> int:
        if type(raw) is not int or not 0 <= raw <= _MAX_COUNT:
            msg = f"{name} is not a whole number from 0 to a billion"
            raise TypeError(msg)
        return raw

    @staticmethod
    def _flag(name: str, raw: object) -> bool:
        if type(raw) is not bool:
            msg = f"{name} is not true or false"
            raise TypeError(msg)
        return raw

    @staticmethod
    def _text(name: str, raw: object) -> str:
        if type(raw) is not str:
            msg = f"{name} is not text"
            raise TypeError(msg)
        return terminal_safe(raw[: _MAX_TEXT * 4])[:_MAX_TEXT]

    @staticmethod
    def _invites(raw: object) -> tuple[tuple[str, str], ...]:
        if not isinstance(raw, list):
            msg = "invites is not a list"
            raise TypeError(msg)
        listed = cast("list[object]", raw)[:_MAX_INVITES]
        invites: list[tuple[str, str]] = []
        for item in listed:
            if not isinstance(item, dict):
                msg = "an invite is not a sender and a tty"
                raise TypeError(msg)
            entry = cast("dict[str, object]", item)
            sender, tty = entry["from"], entry["tty"]
            if type(sender) is not str or type(tty) is not str:
                msg = "an invite's sender or tty is not text"
                raise TypeError(msg)
            invites.append((sender, tty))
        return tuple(invites)

    @staticmethod
    def _wall(raw: object) -> WallPost | None:
        """Return the wall *raw* describes; a malformed one is logged and skipped."""
        if raw is None:
            return None
        try:
            return WallPost.model_validate(raw)
        except ValidationError as exc:
            # Say which fields, never what was in them: a wall is another session's
            # text, and the error would quote it.
            errors = exc.errors(
                include_input=False, include_url=False, include_context=False
            )
            cause = ", ".join(
                sorted({f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in errors})
            )
            if cause not in _WALL_TOLD:
                _WALL_TOLD.add(cause)
                logger.warning("biffd sent a wall this client cannot read (%s)", cause)
            return None


@final
class SnapshotHub:
    """Hands each snapshot the channel feed takes to whatever shows them.

    The feed is made before the server whose tools show the snapshots, so the two
    meet here: the feed asks for a ticket and offers the snapshot, and the display,
    once there is one, takes both.
    """

    __slots__ = ("_sink",)

    _sink: SnapshotSink | None

    def __new__(cls) -> Self:
        """Create a hub with nothing to show to."""
        self = super().__new__(cls)
        self._sink = None
        return self

    def show_in(self, sink: SnapshotSink) -> None:
        """Hand every snapshot offered from now on to *sink*."""
        self._sink = sink

    def ticket(self) -> int:
        """Return the number of a request for a snapshot about to be made."""
        return 0 if self._sink is None else self._sink.ticket()

    def open(self) -> None:
        """Let the display draw: a session is followed."""
        if self._sink is not None:
            self._sink.open()

    def close(self) -> None:
        """Stop the display: the session is no longer followed."""
        if self._sink is not None:
            self._sink.close()

    async def show(self, snapshot: ArrivalsSnapshot, ticket: int) -> None:
        """Show *snapshot*, if there is anything to show it."""
        if self._sink is not None:
            await self._sink.show(snapshot, ticket)
