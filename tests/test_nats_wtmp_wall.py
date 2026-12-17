"""Session history and the team wall of a NATS relay."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

import pytest
from nats.js.errors import KeyNotFoundError

from biff.nats_relay import NatsRelay

if TYPE_CHECKING:
    from collections.abc import Awaitable


def _wired(monkeypatch: pytest.MonkeyPatch) -> tuple[NatsRelay, MagicMock, MagicMock]:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test", stream_prefix="t")
    js = MagicMock()
    kv = MagicMock()

    async def tracked(_what: str, awaitable: Awaitable[object]) -> object:
        return await awaitable

    monkeypatch.setattr(
        relay._link, "ensure_connected", AsyncMock(return_value=(js, kv))
    )
    monkeypatch.setattr(relay._link, "tracked", tracked)
    monkeypatch.setattr(relay, "_publish_wall_notification", AsyncMock())
    return relay, js, kv


async def test_history_reads_as_empty_when_the_stream_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, _ = _wired(monkeypatch)
    relay._link._wtmp_available = False
    assert await relay.get_wtmp() == []


async def test_the_last_repo_of_a_session_is_unknown_without_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, _ = _wired(monkeypatch)
    relay._link._wtmp_available = False
    assert await relay.last_session_repo("kai:ab12") is None


def test_a_wtmp_subject_is_repo_and_user() -> None:
    relay = NatsRelay(repo_name="test", stream_prefix="t")
    assert relay._wtmp_subject("kai") == "t.test.wtmp.kai"


async def test_an_absent_wall_reads_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    relay, _, kv = _wired(monkeypatch)
    kv.get = AsyncMock(side_effect=KeyNotFoundError())
    assert await relay.get_wall() is None


async def test_clearing_a_wall_deletes_its_key_and_pokes_the_repo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, kv = _wired(monkeypatch)
    kv.delete = AsyncMock()
    poke = AsyncMock()
    monkeypatch.setattr(relay, "_publish_wall_notification", poke)
    await relay.set_wall(None)
    assert kv.delete.await_args.args[0] == "test.wall"
    poke.assert_awaited_once_with("test")


async def test_a_wall_for_a_repo_with_a_dot_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, _ = _wired(monkeypatch)
    with pytest.raises(ValueError, match="Invalid repo name"):
        await relay.set_wall_for_repo("a.b", None)
