"""What the status bar shows of a session: the content of its unread file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from biff.wire.models import UnreadSummary

__all__ = ["StatusRow", "UnreadStatus"]


class StatusRow(Protocol):
    """One wall or talk line the status bar rotates through."""

    @property
    def kind(self) -> str:
        """What the row is: a wall or a talk line."""
        ...

    @property
    def text(self) -> str:
        """The line shown."""
        ...


@dataclass(frozen=True, slots=True)
class UnreadStatus:
    """One session's status line: who it is, its unread count, and what rotates.

    *display_items* is the rotation of rows the status bar cycles through, by
    time, on its own.
    """

    summary: UnreadSummary
    repo_name: str
    user: str
    tty_name: str
    biff_enabled: bool
    display_items: tuple[StatusRow, ...] = ()
    plan: str = ""
