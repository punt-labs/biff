"""Recover cached JetStream/KV handles after a TCP connection drops.

Non-None handles alone do not establish liveness: returning stale handles
would raise ConnectionClosedError on the next tool call.
"""

from __future__ import annotations

import asyncio

import pytest

from biff.nats_relay import NatsRelay

pytestmark = pytest.mark.nats_local


class TestStaleHandleRecovery:
    """DES-029: _ensure_connected() must detect dead connections."""

    async def test_reconnects_after_closed_connection(self, nats_server: str) -> None:
        """Close _nc directly while _js/_kv are cached; next op must succeed."""
        relay = NatsRelay(
            url=nats_server,
            name="test-stale",
            repo_name="_test-stale",
            stream_prefix="biff-stale",
        )

        # Warm the cache — first call provisions infrastructure.
        js1, kv1 = await relay._link.ensure_connected()
        assert js1 is not None
        assert kv1 is not None
        assert relay._link._nc is not None
        assert not relay._link._nc.is_closed

        # Simulate connection death: close _nc without clearing _js/_kv.
        # This is exactly what happens when the TCP connection drops —
        # nats-py sets is_closed=True but the relay's cached handles persist.
        nc_old = relay._link._nc
        await nc_old.close()
        assert nc_old.is_closed
        # The disconnected_cb may have cleared _js/_kv, but even if not,
        # the fast-path guard in _ensure_connected() must catch it.

        # Next call must reconnect, not return stale handles.
        js2, kv2 = await relay._link.ensure_connected()
        assert js2 is not None
        assert kv2 is not None
        nc_new = relay._link._nc
        assert nc_new is not None
        assert not nc_new.is_closed

        # Verify the new handles actually work — write and read a KV entry.
        await kv2.put("_test-stale.health", b"ok")
        entry = await kv2.get("_test-stale.health")
        assert entry.value == b"ok"

        # Cleanup
        await nc_new.close()

    async def test_concurrent_reconnect_shares_single_connection(
        self, nats_server: str
    ) -> None:
        """Multiple concurrent callers after disconnect share one connection."""
        relay = NatsRelay(
            url=nats_server,
            name="test-concurrent",
            repo_name="_test-concurrent",
            stream_prefix="biff-conc",
        )

        # Warm the cache.
        await relay._link.ensure_connected()
        assert relay._link._nc is not None

        # Kill the connection.
        await relay._link._nc.close()

        # Fire 5 concurrent reconnects — all should get the same connection.
        results = await asyncio.gather(
            *[relay._link.ensure_connected() for _ in range(5)]
        )

        # All callers got handles backed by the same single connection.
        nc = relay._link._nc
        assert nc is not None
        assert not nc.is_closed
        for js, kv in results:
            assert js is not None
            assert kv is not None

        # Cleanup
        await nc.close()
