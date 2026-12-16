"""The connection of a NATS relay, before it dials and after it closes."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from biff.daemon.stores.nats_link import NatsLink
from biff.nats_relay import NatsRelay


def _relay() -> NatsRelay:
    return NatsRelay(url="tls://fake:4222", repo_name="test")


def test_a_relay_owns_one_link() -> None:
    assert isinstance(_relay()._link, NatsLink)


def test_a_new_relay_holds_no_handles() -> None:
    assert _relay()._link._cached_handles() is None


def test_a_new_link_has_no_client() -> None:
    assert _relay()._link.client is None


def test_a_new_relay_has_counted_no_requests() -> None:
    relay = _relay()
    assert (relay.total_attempts, relay.total_timeouts) == (0, 0)


def test_a_new_relay_has_dialed_no_client() -> None:
    assert _relay().connection_generation == 0


async def test_a_closed_relay_refuses_to_connect() -> None:
    relay = _relay()
    await relay.close()
    with pytest.raises(ConnectionError, match="closed"):
        await relay.get_nc()


async def test_a_closed_relay_refuses_a_poke_client() -> None:
    relay = _relay()
    await relay.close()
    with pytest.raises(ConnectionError, match="closed"):
        await relay._link.live_nc_or_reconnect()


async def test_a_live_client_is_returned_without_reconnecting() -> None:
    relay = _relay()
    nc = MagicMock(is_closed=False)
    relay._link._nc = nc
    assert await relay._link.live_nc_or_reconnect() is nc


async def test_flush_does_nothing_without_a_client() -> None:
    await _relay().flush()


async def test_closing_discards_the_client_it_held() -> None:
    relay = _relay()
    relay._link._nc = MagicMock(is_closed=False, close=AsyncMock())
    await relay.close()
    assert relay._link.client is None
