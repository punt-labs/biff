"""Coordinate overlapping reads of one non-consuming broadcast inbox."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from weakref import WeakSet

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from uuid import UUID

    from biff.wire.models import Message

    type Acknowledge = Callable[[], Awaitable[None]]

_MAX_HOLD = 30.0


@dataclass(frozen=True, eq=False, slots=True, weakref_slot=True)
class _Receipt:
    """Keep a batch reserved only while its acknowledgement is pending."""

    owner: object
    active: Callable[[], bool]
    ids: set[UUID]
    expires: float


@dataclass(frozen=True, slots=True, weakref_slot=True)
class SharedReads:
    """Protect the fetch-to-reservation interval against reads and late marks."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _pending: WeakSet[_Receipt] = field(default_factory=WeakSet[_Receipt])

    def available(self, reader: object, messages: list[Message]) -> list[Message]:
        """Exclude shared rows in another session's outstanding replies."""
        if not self._pending:
            return messages
        now = asyncio.get_running_loop().time()
        busy: set[UUID] = set()
        for receipt in list(self._pending):
            if now >= receipt.expires or not receipt.active():
                self._pending.discard(receipt)
            elif receipt.owner is not reader:
                busy.update(receipt.ids)
        return [m for m in messages if ":" in m.to_user or m.id not in busy]

    def reserve(
        self,
        reader: object,
        batch: list[Message],
        mark: Acknowledge,
        active: Callable[[], bool],
    ) -> Acknowledge:
        """Tie the reservation to the returned callback, not the session lifetime."""
        shared = {m.id for m in batch if ":" not in m.to_user}
        if not shared:
            return mark
        expires = asyncio.get_running_loop().time() + _MAX_HOLD
        receipt = _Receipt(reader, active, shared, expires)
        self._pending.add(receipt)

        async def confirm() -> None:
            async with self.lock:
                try:
                    await mark()
                finally:
                    self._pending.discard(receipt)

        return confirm
