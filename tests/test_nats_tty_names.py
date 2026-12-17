"""Tty name reservations and reclaim hints in a NATS relay."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from nats.js.errors import KeyWrongLastSequenceError

from biff.nats_relay import NatsRelay


def _wired(monkeypatch: pytest.MonkeyPatch) -> tuple[NatsRelay, MagicMock, MagicMock]:
    relay = NatsRelay(url="tls://fake:4222", repo_name="test", stream_prefix="t")
    js = MagicMock()
    names = MagicMock()
    monkeypatch.setattr(
        relay._link, "ensure_connected", AsyncMock(return_value=(js, None))
    )
    monkeypatch.setattr(relay._link, "ensure_names_kv", AsyncMock(return_value=names))
    return relay, js, names


async def test_a_free_name_is_reserved(monkeypatch: pytest.MonkeyPatch) -> None:
    relay, _, names = _wired(monkeypatch)
    names.create = AsyncMock()
    assert await relay.reserve_tty_name("kai", "tty1", "kai:ab12") is True
    assert names.create.await_args.args[0] == "kai.tty1"


async def test_a_taken_name_is_not_reserved(monkeypatch: pytest.MonkeyPatch) -> None:
    relay, _, names = _wired(monkeypatch)
    names.create = AsyncMock(side_effect=KeyWrongLastSequenceError())
    assert await relay.reserve_tty_name("kai", "tty1", "kai:ab12") is False


async def test_a_name_held_by_another_session_is_not_released(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, names = _wired(monkeypatch)
    names.get = AsyncMock(return_value=SimpleNamespace(value=b"kai:zz99", revision=3))
    names.delete = AsyncMock()
    assert await relay.release_tty_name_if("kai", "tty1", "kai:ab12") is False
    names.delete.assert_not_awaited()


async def test_the_reserved_names_skip_the_reclaim_hints(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, _ = _wired(monkeypatch)
    subjects = {"$KV.t-names.kai.tty1": 1, "$KV.t-names.kai.sid.abc": 1}
    js.stream_info = AsyncMock(
        return_value=SimpleNamespace(state=SimpleNamespace(subjects=subjects))
    )
    assert await relay.list_reserved_names("kai") == ["tty1"]


async def test_a_hint_is_stored_under_the_session_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, names = _wired(monkeypatch)
    names.put = AsyncMock()
    await relay.set_session_tty_hint("kai", "2f5a1c3e-1b2d", "tty3")
    assert names.put.await_args.args == ("kai.sid.2f5a1c3e-1b2d", b"tty3")


async def test_a_hint_with_a_malformed_name_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, _ = _wired(monkeypatch)
    with pytest.raises(ValueError, match="name"):
        await relay.set_session_tty_hint("kai", "2f5a1c3e-1b2d", "a.b")
