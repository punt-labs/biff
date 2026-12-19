"""One client's outstanding notice and bounded send budget across reconnects."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import final

from biff.wire.frames import EventKind

__all__ = ["Delivery"]


@final
@dataclass(slots=True)
class Delivery:
    """Remember one unacknowledged kind, never the underlying event or content."""

    _number: int = 0
    _pending: EventKind | None = None
    _sent: bool = False
    _mark: int | None = None
    _count: int = 0
    _due: deque[tuple[EventKind, int]] = field(
        default_factory=deque[tuple[EventKind, int]]
    )
    _wall: str | None = None
    _last: dict[EventKind, float] = field(default_factory=dict[EventKind, float])
    _recent: deque[float] = field(default_factory=deque[float])

    @property
    def initialized(self) -> bool:
        """Return whether the watcher reached its first inbox snapshot."""
        return self._mark is not None

    @property
    def pending(self) -> EventKind | None:
        """Return the kind still due, including an unsent change held by mesg."""
        return self._pending

    @property
    def full(self) -> bool:
        """Pause observation at a bounded backlog of consecutive groups."""
        return len(self._due) >= 1024

    def change(self, kind: EventKind, quantity: int = 1) -> None:
        """Remember observed kinds in order without retaining any payload."""
        if self._due and self._due[-1][0] == kind:
            quantity += self._due.pop()[1]
        self._due.append((kind, quantity))
        self._advance()

    def acknowledge(self, number: int) -> bool:
        """Ignore stale, duplicate and speculative acknowledgements."""
        if self._sent and self._number == number:
            self._pending = None
            self._sent = False
            self._advance()
            return True
        return False

    def allowed(self, kind: EventKind, now: float) -> bool:
        """Apply DES-087 to attempts, including retries and new connections."""
        while self._recent and self._recent[0] + 600 <= now:
            self._recent.popleft()
        if len(self._recent) >= 10:
            return False
        return kind not in self._last or self._last[kind] + 30 <= now

    def record(self, kind: EventKind, now: float) -> int:
        """Charge before writing: a failed transport may still have delivered."""
        self._recent.append(now)
        self._last[kind] = now
        self._sent = True
        return self._number

    def reconcile(self, mark: int, unread: int) -> None:
        """Accrue observable arrivals even while another notice awaits its ack.

        A new or expired client takes the snapshot as its baseline. Otherwise
        each net unread increase proves one arrival. A rising mark proves at
        least one even when reads hide the increase. It can be a timestamp or
        a shared stream position, so its distance says nothing about quantity.
        Changes hidden from both readings cannot be reconstructed.
        """
        if self._mark is not None:
            arrivals = max(unread - self._count, int(mark > self._mark))
            if arrivals:
                self.change("mail", arrivals)
            elif unread < self._count:
                self.change("unread")
        self.inbox(mark, unread)

    def _advance(self) -> None:
        """Keep one numbered notice and only counters for later changes."""
        if self._pending is not None or not self._due:
            return
        kind, quantity = self._due.popleft()
        if quantity > 1:
            self._due.appendleft((kind, quantity - 1))
        self._number += 1
        self._pending = kind
        self._sent = False

    def inbox(self, mark: int, unread: int) -> None:
        """Remember only inbox counters, never a replay log."""
        self._mark = mark
        self._count = unread

    def new_wall(self, posted: str) -> bool:
        """Do not renumber the same active wall on every reconnect."""
        previous = self._wall
        self._wall = posted
        return previous != posted
