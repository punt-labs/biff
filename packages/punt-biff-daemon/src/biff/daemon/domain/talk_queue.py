"""The bounded queue of talk frames waiting to be read, with its overflow count."""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import replace
from typing import TYPE_CHECKING, Self, final

from biff.wire.talk_types import QueuedNotification

if TYPE_CHECKING:
    from collections.abc import Sequence

    from biff.wire.invite_expiry import InviteExpiry
    from biff.wire.talk_types import TalkNotification

logger = logging.getLogger(__name__)

_OVERFLOW_WARNING = "talk queue full: dropping the oldest frames"

MAX_TALK_QUEUE = 100
"""Bound on the notification queue (talk.tex ``maxQueueLen``, DES-044).

An unbounded queue is a flood/DoS vector: a peer can enqueue faster than
the 2s poll drains, growing memory without limit.  The queue is capped
with drop-oldest so the newest ``MAX_TALK_QUEUE`` notifications are
always retained.
"""


@final
class TalkQueue:
    """Frames received and not yet read, oldest first, capped at a limit.

    An unbounded queue is a flood vector: a peer can enqueue faster than the
    poll drains, growing memory without limit.  At the limit the oldest frame
    is dropped, so the newest *limit* frames are always kept, and the drops
    are counted until :meth:`take_dropped` reads them (talk.tex
    ``ReceiveOverflow``).  The log warns once per count: at the first drop
    after :meth:`take_dropped` last reported, so a flood logs one line and the
    reader is told how many frames it lost.  Each frame keeps its arrival time,
    the anchor of an undrained invite's time-to-live.
    """

    __slots__ = ("_dropped", "_items", "_limit", "_mark")

    _limit: int
    _items: deque[QueuedNotification]
    _dropped: int
    _mark: int

    def __new__(cls, limit: int) -> Self:
        """Create an empty queue that keeps at most *limit* frames."""
        self = super().__new__(cls)
        self._limit = limit
        self._items = deque()
        self._dropped = 0
        self._mark = time.time_ns() // 1000
        return self

    def __len__(self) -> int:
        """Return how many frames wait."""
        return len(self._items)

    def notifications(self) -> tuple[TalkNotification, ...]:
        """Return the waiting frames, oldest first, leaving them queued."""
        return tuple(q.notif for q in self._items)

    def arrival_marks(self) -> dict[str, int]:
        """Return the newest queued revision of each prompt-worthy kind."""
        marks: dict[str, int] = {}
        for item in self._items:
            kind = item.notif.ntype
            if kind in ("invite", "message") and item.notif.mark:
                marks[kind] = item.notif.mark
        return marks

    def invite_senders(self) -> tuple[str, ...]:
        """Return the distinct senders of waiting invites, in arrival order."""
        return tuple(
            dict.fromkeys(q.notif.nfrom for q in self._items if q.notif.is_invite)
        )

    def push(self, notif: TalkNotification) -> None:
        """Append *notif*, dropping the oldest frame when the queue is full."""
        if len(self._items) >= self._limit and not self._dropped:
            # once until take_dropped reports the drops, however long the flood
            logger.warning(_OVERFLOW_WARNING)
        # Sequence numbers survive a drain and never change the invite TTL.
        self._mark += 1
        marked = replace(notif, mark=self._mark)
        self._items.append(QueuedNotification(marked, time.monotonic()))
        self._trim()

    def requeue(self, notifs: Sequence[TalkNotification]) -> None:
        """Put frames a cut-off read took back at the head of the queue.

        They are older than anything queued since, so over the limit they are
        the first dropped, as overflow drops the oldest.
        """
        now = time.monotonic()
        self._items.extendleft(QueuedNotification(n, now) for n in reversed(notifs))
        if len(self._items) > self._limit and not self._dropped:
            logger.warning(_OVERFLOW_WARNING)
        self._trim()

    def _trim(self) -> None:
        """Drop the oldest frames past the limit, counting each one dropped."""
        while len(self._items) > self._limit:
            self._items.popleft()
            self._dropped += 1

    def withdraw(self, inviter: str, withdraw_key: str) -> bool:
        """Remove the invite *withdraw_key* of *inviter* sent; say whether one was."""
        before = len(self._items)
        kept = (q for q in self._items if not q.withdrawn_by(inviter, withdraw_key))
        self._items = deque(kept)
        return len(self._items) != before

    def expire(self, expiry: InviteExpiry, clock: float) -> int:
        """Drop the invites *expiry* judges stale at *clock*; return how many."""
        before = len(self._items)
        self._items = expiry.queued(self._items, clock)
        return before - len(self._items)

    def take_all(self) -> list[QueuedNotification]:
        """Remove and return every frame, oldest first, with its arrival time."""
        taken = list(self._items)
        self._items.clear()
        return taken

    def take_invites(self) -> list[QueuedNotification]:
        """Remove and return the invites, leaving every other frame in place."""
        invites = [q for q in self._items if q.notif.is_invite]
        self._items = deque(q for q in self._items if not q.notif.is_invite)
        return invites

    def take_dropped(self) -> int:
        """Return how many frames overflow dropped since the last call, and reset."""
        dropped, self._dropped = self._dropped, 0
        return dropped
