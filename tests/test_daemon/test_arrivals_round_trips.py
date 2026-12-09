"""``arrivals`` reads what it can at once: on a slow relay each read is a second."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from biff.relay import LocalRelay

if TYPE_CHECKING:
    from pathlib import Path

    from biff.models import UnreadSummary, UserSession, WallPost
    from tests.test_daemon.conftest import Harness

_HELD: Final = 0.05


class Timed(LocalRelay):
    """A relay whose reads each take a moment, and that notes how they overlap."""

    def __init__(self, data_dir: Path) -> None:
        super().__init__(data_dir)
        self.running = 0
        self.peak = 0
        self.events: list[str] = []
        self.watching = False

    async def _held(self, name: str) -> None:
        if not self.watching:
            return
        self.events.append(f"{name} start")
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(_HELD)
        finally:
            self.running -= 1
        self.events.append(f"{name} end")

    async def inbox_high_water(self, session_key: str) -> int:
        await self._held("mark")
        return await super().inbox_high_water(session_key)

    async def get_unread_summary(self, session_key: str) -> UnreadSummary:
        await self._held("unread")
        return await super().get_unread_summary(session_key)

    async def get_wall(self, *, repo: str | None = None) -> WallPost | None:
        await self._held("wall")
        return await super().get_wall(repo=repo)

    async def get_session(self, session_key: str) -> UserSession | None:
        await self._held("session")
        return await super().get_session(session_key)


async def _arrivals(harness: Harness) -> Timed:
    relays: list[Timed] = []

    def build(directory: Path) -> Timed:
        relay = Timed(directory)
        relays.append(relay)
        return relay

    harness.factory.relay_type = build
    kai = await harness.connect("s-kai", "kai", cwd="/work/org-repo")
    relays[0].watching = True
    await kai.request("arrivals")
    return relays[0]


async def test_arrivals_overlaps_the_reads_that_do_not_depend_on_each_other(
    harness: Harness,
) -> None:
    relay = await _arrivals(harness)

    assert relay.peak >= 3, relay.events


async def test_arrivals_reads_the_unread_count_after_the_mark(
    harness: Harness,
) -> None:
    relay = await _arrivals(harness)

    assert relay.events.index("mark end") < relay.events.index("unread start")
