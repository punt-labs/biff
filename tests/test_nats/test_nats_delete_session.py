"""Ending a session removes its row and its inbox consumer together."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

from nats.js.errors import NotFoundError

from biff.nats_relay import NatsRelay


class SlowStore:
    """Stands in for the bucket and the stream: each request takes a moment."""

    def __init__(self) -> None:
        self._running = 0
        self.peak = 0
        self.requests: list[str] = []

    async def _request(self, name: str) -> None:
        self.requests.append(name)
        self._running += 1
        self.peak = max(self.peak, self._running)
        try:
            await asyncio.sleep(0.05)
        finally:
            self._running -= 1

    async def delete(self, key: str) -> None:
        await self._request("kv.delete")

    async def delete_consumer(self, stream: str, durable: str) -> None:
        await self._request("delete_consumer")
        raise NotFoundError


async def test_the_row_and_the_consumer_are_deleted_together() -> None:
    relay = NatsRelay(url="nats://relay.example.com:4222", repo_name="test")
    store = SlowStore()

    async def connected() -> tuple[SlowStore, SlowStore]:
        return store, store

    with patch.object(relay, "_ensure_connected", connected):
        await relay.delete_session("kai:tty1")

    assert (sorted(store.requests), store.peak) == (
        ["delete_consumer", "kv.delete"],
        2,
    )
