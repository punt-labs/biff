"""Session presence rows of a NATS relay."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock

from nats.js.errors import KeyNotFoundError

from biff.daemon.stores.nats_sessions import RESERVED_KV_NAMESPACES
from biff.nats_relay import NatsRelay
from biff.wire.models import UserSession

if TYPE_CHECKING:
    from collections.abc import Awaitable

    import pytest


def _wired(monkeypatch: pytest.MonkeyPatch) -> tuple[NatsRelay, MagicMock, MagicMock]:
    relay = NatsRelay(url="tls://fake:4222", repo_name="acme__app", stream_prefix="t")
    js = MagicMock()
    kv = MagicMock()

    async def tracked(_what: str, awaitable: Awaitable[object]) -> object:
        return await awaitable

    monkeypatch.setattr(
        relay._link, "ensure_connected", AsyncMock(return_value=(js, kv))
    )
    monkeypatch.setattr(relay._link, "tracked", tracked)
    return relay, js, kv


def test_the_key_namespace_is_not_a_session() -> None:
    assert "key" in RESERVED_KV_NAMESPACES


async def test_a_session_is_stored_under_its_row_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, _, kv = _wired(monkeypatch)
    kv.put = AsyncMock()
    await relay.update_session(UserSession(user="kai", tty="ab12"))
    assert kv.put.await_args.args[0] == "acme__app.kai.ab12"


async def test_an_absent_session_reads_as_none(monkeypatch: pytest.MonkeyPatch) -> None:
    relay, _, kv = _wired(monkeypatch)
    kv.get = AsyncMock(side_effect=KeyNotFoundError())
    assert await relay.get_session("kai:ab12") is None


async def test_org_discovery_names_the_repos_and_skips_reserved_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, _ = _wired(monkeypatch)
    subjects = {
        "$KV.t-sessions.acme__app.kai.ab12": 1,
        "$KV.t-sessions.acme__lib.eric.cd34": 1,
        "$KV.t-sessions.acme__x.key.abc": 1,
    }
    js.stream_info = AsyncMock(
        return_value=SimpleNamespace(state=SimpleNamespace(subjects=subjects))
    )
    assert await relay.discover_repos_for_org("acme") == {"acme__app", "acme__lib"}


async def test_a_failed_org_discovery_reads_as_no_repos(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    relay, js, _ = _wired(monkeypatch)
    js.stream_info = AsyncMock(side_effect=OSError("down"))
    assert await relay.discover_repos_for_org("acme") == frozenset()
