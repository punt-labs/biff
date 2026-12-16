"""How the ``wall`` tool and the status line show a wall."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.wire._formatting import terminal_safe
from biff.wire.sender_text import SenderText
from biff.wire.wall_format import format_remaining

if TYPE_CHECKING:
    from biff.wire.models import WallPost

__all__ = ["WALL_BASE_DESCRIPTION", "WallDescription"]

WALL_BASE_DESCRIPTION = (
    "Broadcast a message to the whole team. "
    "The message appears on every teammate's status bar and tool list. "
    "Use clear=True to remove an active wall."
)


@final
class WallDescription:
    """The text a posted wall is shown with.

    The wall's text and sender are another session's words: the status line
    gets no terminal escapes, and the sender is bounded however long its parts.
    """

    __slots__ = ("_wall",)

    _wall: WallPost

    def __new__(cls, wall: WallPost) -> Self:
        """Describe *wall*."""
        self = super().__new__(cls)
        self._wall = wall
        return self

    @property
    def line(self) -> str:
        """Return the status line's text for the wall."""
        return f"{self._sender}: {terminal_safe(self._wall.text)}"

    @property
    def description(self) -> str:
        """Return the ``wall`` tool's description while the wall is up."""
        wall = self._wall
        return (
            f"[WALL] {SenderText.body(wall.text)} — {self._sender}, "
            "expires in "
            f"{format_remaining(wall.expires_at)}. Use wall(clear=True) to remove."
        )

    @property
    def _sender(self) -> str:
        return SenderText.sender(self._wall.from_user, self._wall.from_tty)
