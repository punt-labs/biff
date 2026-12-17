"""Reading a NATS relay's inboxes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from biff.nats_relay import NatsRelay

if TYPE_CHECKING:
    from collections.abc import Awaitable

    import pytest


def _wired(monkeypatch: pytest.MonkeyPatch) -> tuple[NatsRelay, MagicMock]:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test", stream_prefix="t")
    js = MagicMock()

    async def tracked(_what: str, awaitable: Awaitable[object]) -> object:
        return await awaitable

    monkeypatch.setattr(
        relay._link, "ensure_connected", AsyncMock(return_value=(js, None))
    )
    monkeypatch.setattr(relay._link, "tracked", tracked)
    return relay, js


def test_a_nats_relay_consumes_on_fetch() -> None:
    assert NatsRelay.consumes_on_fetch is True


async def test_marking_a_session_message_read_does_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js = _wired(monkeypatch)
    await relay.mark_read("kai:ab12", [uuid4()])
    assert js.mock_calls == []


async def test_the_unread_count_adds_the_tty_and_the_user_inbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js = _wired(monkeypatch)

    async def stream_info(_stream: str, *, subjects_filter: str) -> SimpleNamespace:
        counts = {"t.test.inbox.kai.ab12": 2, "t.test.inbox.kai": 3}
        return SimpleNamespace(
            state=SimpleNamespace(subjects={subjects_filter: counts[subjects_filter]})
        )

    js.stream_info = stream_info
    assert (await relay.get_unread_summary("kai:ab12")).count == 5


async def test_the_high_water_is_the_larger_last_sequence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js = _wired(monkeypatch)
    seqs = {"t.test.inbox.kai.ab12": 7, "t.test.inbox.kai": 4}

    async def get_last_msg(_stream: str, subject: str) -> SimpleNamespace:
        return SimpleNamespace(seq=seqs[subject])

    js.get_last_msg = get_last_msg
    assert await relay.inbox_high_water("kai:ab12") == 7
