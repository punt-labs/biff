"""An attached session that nothing happens to asks the relay for little, and no more.

biffd reads each attached session's mail mark and wall once per poll interval, on
its own clock, and the unread count only while mail is unread or a mark rose
(``ArrivalPoll._read``).  This test counts what reaches biffd's NATS relay while a
fed session sits idle, so a timer that runs faster than its interval, or a read
that should have been skipped, shows up as a count above the bound.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from typing import TYPE_CHECKING

import pytest

from tests._daemon_rig import running

if TYPE_CHECKING:
    from pathlib import Path

    from biff.nats_relay import NatsRelay
    from biff.wire.models import BiffConfig, UnreadSummary, WallPost
    from tests._daemon_relays import DaemonRelays

pytestmark = pytest.mark.nats_local

# biffd's poll interval for the test, and how many intervals the idle window spans.
_POLL = 0.5
_INTERVALS = 10


def _counting(
    monkeypatch: pytest.MonkeyPatch, relay: NatsRelay, reads: Counter[str]
) -> None:
    """Count, in *reads*, each mark, wall and unread-count read of *relay*."""
    mark = relay.inbox_high_water
    wall = relay.get_wall
    unread = relay.get_unread_summary

    async def counted_mark(session_key: str) -> int:
        reads["mark"] += 1
        return await mark(session_key)

    async def counted_wall(*, repo: str | None = None) -> WallPost | None:
        reads["wall"] += 1
        return await wall(repo=repo)

    async def counted_unread(session_key: str) -> UnreadSummary:
        reads["unread"] += 1
        return await unread(session_key)

    monkeypatch.setattr(relay, "inbox_high_water", counted_mark)
    monkeypatch.setattr(relay, "get_wall", counted_wall)
    monkeypatch.setattr(relay, "get_unread_summary", counted_unread)


class TestIdleRelayLoad:
    """An idle fed session costs one pass per interval: a mark and a wall read."""

    async def test_idle_session_reads_the_relay_once_per_poll_interval(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        config: BiffConfig,
        daemon_relays: DaemonRelays,
    ) -> None:
        """Over ``_INTERVALS`` intervals biffd makes at most one pass per interval.

        A pass waits one interval and then reads, so its period is the interval
        plus the read: a window of ``_INTERVALS * _POLL`` seconds holds at most
        ``_INTERVALS + 1`` passes, counting one that was already waiting when the
        window opened.  Each pass reads the mark once and the wall once.  It reads
        the unread count only when the mark rose or mail is unread, so for a
        session with an empty inbox it never does.  The lower bound proves the
        counters are on the relay the polls use: a poll that did not run at all
        would otherwise pass an upper bound.  Counting starts once the feed's starting
        summary and the attach's own refresh, which read the unread count, are done.
        """
        reads: Counter[str] = Counter()
        async with running(
            tmp_path,
            monkeypatch,
            daemon_relays,
            repo_name=config.repo_name,
            poll_interval=_POLL,
        ) as rig:
            await rig.attach(config, feed=True)
            await rig.feed_summarized()
            _counting(monkeypatch, daemon_relays.nats(config.repo_name), reads)
            await asyncio.sleep(_INTERVALS * _POLL)
            idle = Counter(reads)  # what stopping the daemon reads is not idle

        passes = range(_INTERVALS // 2, _INTERVALS + 2)
        assert idle["mark"] in passes, f"mark reads over idle intervals: {idle}"
        assert idle["wall"] in passes, f"wall reads over idle intervals: {idle}"
        assert idle["unread"] == 0, f"unread counts read while idle: {idle}"
