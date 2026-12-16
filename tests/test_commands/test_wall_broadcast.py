"""Tests for the per-repo wall broadcast."""

from __future__ import annotations

import asyncio
import logging
from typing import cast

import pytest

from biff.daemon.domain.relay_port import Relay
from biff.daemon.operations.wall_broadcast import (
    _broadcast_to_each,
    broadcast_wall_to_repos,
)
from biff.nats_relay import NatsRelay
from tests._unused import unused


class _Relay:
    """A relay whose per-repo write raises the exception named for that repo."""

    def __init__(self, outcomes: dict[str, BaseException | None]) -> None:
        self._outcomes = outcomes

    async def set_wall_for_repo(self, repo: str, wall: object) -> None:
        unused(wall)
        if (outcome := self._outcomes[repo]) is not None:
            raise outcome


def _relay(outcomes: dict[str, BaseException | None]) -> NatsRelay:
    return cast("NatsRelay", _Relay(outcomes))


class TestBroadcastToEach:
    async def test_cancellation_is_reraised(self) -> None:
        relay = _relay({"a": asyncio.CancelledError(), "b": None})
        with pytest.raises(asyncio.CancelledError):
            await _broadcast_to_each(relay, ["a", "b"], None)

    async def test_failure_keeps_its_traceback(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        relay = _relay({"a": RuntimeError("boom")})
        with caplog.at_level(logging.WARNING):
            failed = await _broadcast_to_each(relay, ["a"], None)
        assert set(failed) == {"a"}
        (record,) = caplog.records
        assert record.exc_info is not None
        assert isinstance(record.exc_info[1], RuntimeError)


class _WholeWall:
    """A relay that is not NATS but can write one repo's wall, as NATS can."""

    def __init__(self) -> None:
        self.repos: list[str] = []
        self.whole = 0

    async def set_wall(self, wall: object) -> None:
        unused(wall)
        self.whole += 1

    async def set_wall_for_repo(self, repo: str, wall: object) -> None:
        unused(wall)
        self.repos.append(repo)


class TestBroadcastWallToRepos:
    async def test_a_relay_that_writes_one_repo_is_written_per_repo(self) -> None:
        relay = _WholeWall()
        failed = await broadcast_wall_to_repos(
            cast("Relay", relay), frozenset({"a", "b", ""}), wall=None, target_repo=None
        )
        assert (failed, sorted(relay.repos), relay.whole) == ({}, ["a", "b"], 0)

    async def test_a_named_repo_is_written_alone(self) -> None:
        relay = _WholeWall()
        await broadcast_wall_to_repos(
            cast("Relay", relay), frozenset({"a", "b"}), wall=None, target_repo="b"
        )
        assert (relay.repos, relay.whole) == (["b"], 0)
