"""Unit tests for NatsRelay connection-wedge recovery.

Regression coverage for the production incident where a NATS
``unexpected EOF`` sent every MCP server into a state where
``_open_connection`` re-provisioned JetStream/KV on a disconnected
connection with no timeout — blocking forever while holding
``_connect_lock`` and wedging every relay caller.

These tests mock the connection, so they run in tiers 1-2 (no
``nats`` marker, no real server).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from nats.js.errors import BucketNotFoundError, KeyNotFoundError, NotFoundError

from biff.daemon.stores.nats_link import _WEDGE_FORCE_RECONNECT_THRESHOLD
from biff.nats_relay import NatsRelay
from biff.wire.models import RelayConnectError, UserSession
from biff.wire.nats_teardown import NatsTeardown

_LOGGER_NAME = "biff.nats_relay"


def _fake_nc() -> MagicMock:
    """A NATS client stand-in that is open but whose close() is awaitable."""
    nc = MagicMock()
    nc.is_closed = False
    nc.close = AsyncMock()
    nc.connect = AsyncMock()
    return nc


def _live_nc() -> MagicMock:
    """A NATS client stand-in reporting a live, responsive connection."""
    nc = _fake_nc()
    nc.is_connected = True
    return nc


def _wedged_relay() -> tuple[NatsRelay, MagicMock]:
    """A relay with cached handles on a live-looking (half-open) client."""
    relay = NatsRelay(url="tls://fake:4222", repo_name="test")
    nc = _live_nc()
    relay._link._nc = nc
    relay._link._js = MagicMock()
    relay._link._kv = MagicMock()
    relay._link._names_kv = MagicMock()
    relay._health.record_connected(5.0, is_new_connection=True)
    return relay, nc


async def _timeout() -> str:
    raise TimeoutError


async def _ok() -> str:
    return "ok"


async def _hang() -> None:
    """A ``close()`` stuck in ``wait_closed()`` on a half-open socket."""
    await asyncio.sleep(3600)


async def _keynotfound() -> str:
    raise KeyNotFoundError


def _fresh_nc(*_a: object, **_k: object) -> MagicMock:
    """side_effect for the client constructor — hand back a new fake client per call."""
    return _fake_nc()


class TestProvisionTimeout:
    """A blocked provision must not hold _connect_lock forever."""

    @pytest.mark.anyio()
    async def test_blocked_provision_times_out_and_resets(self) -> None:
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        nc = _fake_nc()

        async def _hang(_nc: Any) -> tuple[Any, Any, Any]:
            await asyncio.Event().wait()  # never completes — simulates a dead conn
            raise AssertionError("unreachable")

        with (
            patch(
                "biff.daemon.stores.nats_connector.NatsClient",
                MagicMock(return_value=nc),
            ),
            patch("biff.daemon.stores.nats_connector._CONNECT_PROVISION_TIMEOUT", 0.05),
            patch.object(relay._link, "_provision", _hang),
            pytest.raises(TimeoutError),
        ):
            await relay._link.ensure_connected()

        # The wedged connection is torn down so the next call reconnects fresh.
        assert relay._link._nc is None
        nc.close.assert_awaited_once()

    @pytest.mark.anyio()
    async def test_lock_released_after_timeout(self) -> None:
        """After a provision timeout the lock is free for the next caller."""
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        nc = _fake_nc()

        async def _hang(_nc: Any) -> tuple[Any, Any, Any]:
            await asyncio.Event().wait()
            raise AssertionError("unreachable")

        with (
            patch(
                "biff.daemon.stores.nats_connector.NatsClient",
                MagicMock(return_value=nc),
            ),
            patch("biff.daemon.stores.nats_connector._CONNECT_PROVISION_TIMEOUT", 0.05),
            patch.object(relay._link, "_provision", _hang),
            pytest.raises(TimeoutError),
        ):
            await relay._link.ensure_connected()

        assert not relay._link._connect_lock.locked()

    @pytest.mark.anyio()
    async def test_recovers_on_next_call_after_timeout(self) -> None:
        """A transient block times out; a later healthy provision succeeds."""
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        js, kv, names_kv = MagicMock(), MagicMock(), MagicMock()
        calls = {"n": 0}

        async def _flaky(_nc: Any) -> tuple[Any, Any, Any]:
            calls["n"] += 1
            if calls["n"] == 1:
                await asyncio.Event().wait()  # first attempt wedges
                raise AssertionError("unreachable")
            return js, kv, names_kv  # second attempt succeeds

        with (
            patch(
                "biff.daemon.stores.nats_connector.NatsClient",
                MagicMock(side_effect=_fresh_nc),
            ),
            patch("biff.daemon.stores.nats_connector._CONNECT_PROVISION_TIMEOUT", 0.05),
            patch.object(relay._link, "_provision", _flaky),
        ):
            with pytest.raises(TimeoutError):
                await relay._link.ensure_connected()
            # Second call reconnects and provisions cleanly.
            result_js, result_kv = await relay._link.ensure_connected()

        assert result_js is js
        assert result_kv is kv
        assert relay._link._nc is not None


class TestHalfOpenWedgeRecovery:
    """A half-open connection must be detected and recovered, not looped on.

    Regression coverage for the wedge-recovery path (DES-041): the NATS
    socket stays up but the server stops responding, so every JetStream/KV
    request raises ``nats: timeout``.  nats-py's default keepalive
    (ping_interval=120s, max_outstanding_pings=2) only declares such a
    connection dead after ~240s — during which the poller and heartbeat
    crash-loop with no recovery. Bounded keepalive ensures detection
    happens in ~60-80s, firing nats-py's own reconnect + handle invalidation.
    """

    @staticmethod
    def _connect_and_provision(
        relay: NatsRelay, handles: tuple[Any, Any, Any]
    ) -> MagicMock:
        """Patch ``Client.connect`` (fresh client per call) and ``_provision``."""
        connect = MagicMock(side_effect=_fresh_nc)
        relay._link._provision = AsyncMock(return_value=handles)  # type: ignore[method-assign]
        return connect

    @pytest.mark.anyio()
    async def test_connect_uses_bounded_keepalive(self) -> None:
        """Detection latency must be far below the 240s nats-py default.

        nats-py's ping timer cannot be advanced in a unit test, so verify
        the budget directly through the keepalive parameters passed to
        ``Client.connect``.  ``ping_interval * max_outstanding_pings`` (~60s)
        is the base detection budget; the real trip is up to one interval
        higher (~80s) because nats-py fires when the count *exceeds* the
        max, which the 90s ceiling accommodates.
        """
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect_and_provision(
            relay, (MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()

        stored = relay._link._nc
        assert isinstance(stored, MagicMock)
        assert stored.connect.await_args is not None
        kwargs = stored.connect.await_args.kwargs
        detection = kwargs["ping_interval"] * kwargs["max_outstanding_pings"]
        assert detection <= 90, f"wedge detection {detection}s exceeds 90s budget"
        assert kwargs["max_reconnect_attempts"] == 1
        assert kwargs["connect_timeout"] == 5
        assert kwargs["allow_reconnect"] is False
        stored = relay._link._nc
        assert isinstance(stored, MagicMock)
        stored.options.update.assert_called_once_with(
            allow_reconnect=True,
            connect_timeout=2,
            max_reconnect_attempts=-1,
            reconnect_time_wait=2,
        )

    @pytest.mark.anyio()
    async def test_wedge_detection_invalidates_and_recovers(self) -> None:
        """Ping detection fires disconnect → handles cleared → next call rebuilds.

        Models the sequence prompt keepalive enables: nats-py declares the
        half-open connection dead and invokes ``disconnected_cb``, which
        invalidates cached handles (DES-029); the next relay call then
        rebuilds them on the reconnected client instead of looping forever.
        """
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        js, kv, names_kv = MagicMock(), MagicMock(), MagicMock()
        connect = self._connect_and_provision(relay, (js, kv, names_kv))
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()
            assert relay._link._cached_handles() is not None

            # nats-py's ping loop detects the dead socket and fires the
            # disconnect callback it was registered with.
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_disconnect = stored.connect.await_args.kwargs["disconnected_cb"]
            await on_disconnect()
            assert relay._link._cached_handles() is None

            # The next call rebuilds handles rather than reusing the wedge.
            result_js, result_kv = await relay._link.ensure_connected()

        assert result_js is js
        assert result_kv is kv


class TestProactiveWedgeDetector:
    """N consecutive runtime timeouts force a reconnect without keepalive.

    The keepalive path (DES-041) takes ~60-80s to detect a half-open
    connection.  The proactive detector tears the connection down after
    ``_WEDGE_FORCE_RECONNECT_THRESHOLD`` consecutive JS/KV timeouts on a
    still-connected socket, so the next ``_ensure_connected`` dials a fresh
    client in ~N x per-request-timeout instead.
    """

    @pytest.mark.anyio()
    async def test_threshold_timeouts_force_one_reconnect(self) -> None:
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())

        # Connection torn down and handles cleared so the next call rebuilds.
        nc.close.assert_awaited_once()
        assert relay._link._nc is None
        assert relay._link._js is None
        assert relay._link._kv is None
        assert relay._link._names_kv is None

    @pytest.mark.anyio()
    async def test_next_call_rebuilds_after_forced_reconnect(self) -> None:
        relay, _nc = _wedged_relay()
        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert relay._link._nc is None

        js, kv, names_kv = MagicMock(), MagicMock(), MagicMock()
        relay._link._provision = AsyncMock(return_value=(js, kv, names_kv))  # type: ignore[method-assign]
        with patch(
            "biff.daemon.stores.nats_connector.NatsClient",
            MagicMock(side_effect=_fresh_nc),
        ):
            result_js, result_kv = await relay._link.ensure_connected()

        assert result_js is js
        assert result_kv is kv
        assert relay._link._nc is not None

    @pytest.mark.anyio()
    async def test_below_threshold_then_success_does_not_reconnect(self) -> None:
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        # A single slow request that then recovers must not force a reconnect.
        assert await relay._link.tracked("stream_info", _ok()) == "ok"

        nc.close.assert_not_awaited()
        assert relay._link._nc is nc
        assert relay._health.consecutive_timeouts == 0

    @pytest.mark.anyio()
    async def test_reconnect_fires_once_per_episode(self) -> None:
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert nc.close.await_count == 1
        assert relay._link._nc is None

        # Further timeouts on the torn-down connection must not tear down again.
        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert nc.close.await_count == 1

    @pytest.mark.anyio()
    async def test_reconnecting_socket_is_not_torn_down(self) -> None:
        # If nats-py's keepalive already fired (is_connected False, socket
        # mid-reconnect), the proactive path must not double-tear-down.
        relay, nc = _wedged_relay()
        nc.is_connected = False

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD + 2):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())

        nc.close.assert_not_awaited()
        assert relay._link._nc is nc

    @pytest.mark.anyio()
    async def test_defers_when_client_reconnects_under_lock(self) -> None:
        # Race: the _tracked gate saw is_connected=True and invoked
        # _force_reconnect, but nats-py's keepalive flips the captured client
        # to reconnecting (is_connected False, is_closed still False) before it
        # acquires _connect_lock.  The under-lock guard must defer to nats-py's
        # reconnect, not tear down a client already reconnecting.
        relay, nc = _wedged_relay()

        await relay._link._connect_lock.acquire()
        task = asyncio.ensure_future(
            relay._link._force_reconnect(relay._link._reconnect_epoch)
        )
        await asyncio.sleep(0)  # let the task capture `wedged` and block on lock
        nc.is_connected = False  # keepalive fires while we hold the lock
        relay._link._connect_lock.release()
        await task

        nc.close.assert_not_awaited()
        assert relay._link._nc is nc
        assert relay._link._js is not None


class TestBoundedTeardown:
    """A hung ``close()`` must not hold ``_connect_lock`` indefinitely.

    nats-py's ``close()`` ends in an unbounded ``wait_closed()`` that a
    half-open socket can stall for minutes; ``_force_reconnect`` runs it
    under ``_connect_lock``, so an unbounded teardown freezes every slow-path
    caller (poller, heartbeat).
    """

    @pytest.mark.anyio()
    async def test_teardown_gives_up_on_a_hung_close(self) -> None:
        nc = _fake_nc()
        nc.close = _hang

        with patch("biff.wire.nats_teardown._TEARDOWN_TIMEOUT", 0.05):
            await asyncio.wait_for(NatsTeardown.close(nc), timeout=2.0)

    @pytest.mark.anyio()
    async def test_force_reconnect_releases_lock_after_hung_close(self) -> None:
        relay, nc = _wedged_relay()
        nc.close = _hang

        with patch("biff.wire.nats_teardown._TEARDOWN_TIMEOUT", 0.05):
            await asyncio.wait_for(
                relay._link._force_reconnect(relay._link._reconnect_epoch), timeout=2.0
            )

        assert not relay._link._connect_lock.locked()
        assert relay._link._nc is None


class TestReconnectEpochGuard:
    """A force-reconnect must not tear down a client that transparently
    reconnected between the gate and the under-lock re-check.

    The proactive gate (``_tracked``) captures ``_reconnect_epoch`` when it
    schedules ``_force_reconnect``.  If nats-py completes an in-place reconnect
    on the *same* client object before the teardown acquires ``_connect_lock``,
    the epoch advances past the captured value and the wedge is already healed.
    ``is_connected`` reads ``True`` in both the wedged and the healed state, so
    the epoch is the only signal that distinguishes them; the under-lock guard
    force-closes only when the epoch is unchanged since the gate observed it.
    """

    @staticmethod
    def _dial() -> MagicMock:
        """Patch ``Client.connect`` to hand back a fresh fake client per call."""
        return MagicMock(side_effect=_fresh_nc)

    @pytest.mark.anyio()
    async def test_reconnected_cb_advances_epoch(self) -> None:
        # nats-py's transparent same-object reconnect fires reconnected_cb,
        # which advances the epoch that _generation deliberately does not count.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", self._dial()):
            await relay._link.ensure_connected()
            assert relay._link._reconnect_epoch == 0
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_reconnect = stored.connect.await_args.kwargs["reconnected_cb"]

            await on_reconnect()
            assert relay._link._reconnect_epoch == 1
            await on_reconnect()
            assert relay._link._reconnect_epoch == 2

    @pytest.mark.anyio()
    async def test_transparent_reconnect_defers_teardown(self) -> None:
        # The race: the gate captured epoch 0; a transparent reconnect completes
        # (epoch 0 -> 1) while _force_reconnect blocks on _connect_lock.  The
        # freshly-healed client must be preserved — no teardown, handles intact.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        js, kv, names_kv = MagicMock(), MagicMock(), MagicMock()
        relay._link._provision = AsyncMock(return_value=(js, kv, names_kv))  # type: ignore[method-assign]
        nc = _live_nc()  # socket reads healthy both wedged and healed
        connect = MagicMock(return_value=nc)
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_reconnect = stored.connect.await_args.kwargs["reconnected_cb"]
            gate_epoch = relay._link._reconnect_epoch  # 0, captured at the gate

            await relay._link._connect_lock.acquire()
            task = asyncio.ensure_future(relay._link._force_reconnect(gate_epoch))
            await asyncio.sleep(0)  # capture `wedged`, then block on the lock
            await on_reconnect()  # transparent reconnect completes: epoch 0 -> 1
            relay._link._connect_lock.release()
            await task

        nc.close.assert_not_awaited()
        assert relay._link._nc is nc
        assert relay._link._js is js
        assert relay._link._reconnect_epoch == 1

    @pytest.mark.anyio()
    async def test_wedged_client_without_reconnect_is_torn_down(self) -> None:
        # Contrast: no reconnect completes (epoch unchanged since the gate) — the
        # genuinely-wedged client IS force-closed so the next call rebuilds it.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        nc = _live_nc()
        with patch(
            "biff.daemon.stores.nats_connector.NatsClient", MagicMock(return_value=nc)
        ):
            await relay._link.ensure_connected()
            # Bind to a local so the identity narrowing stays on ``stored`` and
            # does not leak onto ``relay._link._nc`` across the teardown call below,
            # which would make the ``is None`` assert look unreachable to mypy.
            stored = relay._link._nc
            assert stored is nc
            gate_epoch = relay._link._reconnect_epoch  # 0

            await relay._link._force_reconnect(gate_epoch)

        nc.close.assert_awaited_once()
        assert relay._link._nc is None
        assert relay._link._js is None
        assert relay._link._reconnect_epoch == 0

    @pytest.mark.anyio()
    async def test_fresh_dial_resets_epoch(self) -> None:
        # A new dial resets the epoch: the counter tracks reconnects on the
        # *current* client, so a fresh client starts clean (spec invariant
        # connState in {disconnected, closed} => reconnectEpoch = 0).
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", self._dial()):
            await relay._link.ensure_connected()
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_reconnect = stored.connect.await_args.kwargs["reconnected_cb"]
            await on_reconnect()
            assert relay._link._reconnect_epoch == 1

            # Force a teardown, then rebuild — the fresh dial resets the epoch.
            await relay._link._force_reconnect(relay._link._reconnect_epoch)
            await relay._link.ensure_connected()

        assert relay._link._reconnect_epoch == 0

    @pytest.mark.anyio()
    async def test_flush_window_teardown_then_late_cb_heals(self) -> None:
        # Flush-window race: nats-py's transparent reconnect
        # is not atomic — it brings the socket up (is_connected True) and only
        # later fires reconnected_cb (the epoch bump).  A force-teardown that
        # re-checks under the lock in that window reads is_connected True and
        # _reconnect_epoch == gate_epoch, so it force-closes a socket-healthy
        # client.  The deferred reconnected_cb then lands on the reset epoch,
        # leaving _reconnect_epoch == 1 while _nc is None — the transient state
        # the old spec invariant (connState in {disconnected, closed} =>
        # reconnectEpoch = 0) wrongly declared impossible.  The next dial resets
        # the epoch: bounded and self-healing (nats-relay.tex
        # FlushWindowForceTeardown + the eventually-true recovery property).
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        nc = _live_nc()  # socket reads is_connected True throughout the window
        with patch(
            "biff.daemon.stores.nats_connector.NatsClient", MagicMock(return_value=nc)
        ):
            await relay._link.ensure_connected()
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_reconnect = stored.connect.await_args.kwargs["reconnected_cb"]
            gate_epoch = relay._link._reconnect_epoch  # 0, captured at the gate

            # Teardown fires in the flush window: epoch unchanged since the gate
            # and the socket still is_connected, so the guard does NOT skip.
            await relay._link._connect_lock.acquire()
            task = asyncio.ensure_future(relay._link._force_reconnect(gate_epoch))
            await asyncio.sleep(0)  # capture `wedged`, then block on the lock
            relay._link._connect_lock.release()  # epoch is still == gate_epoch here
            await task

            nc.close.assert_awaited_once()
            assert relay._link._nc is None
            assert relay._link._reconnect_epoch == 0

            # The deferred reconnected_cb lands AFTER the teardown; _generation
            # is unchanged, so it is not superseded and bumps the reset epoch.
            await on_reconnect()
            assert relay._link._reconnect_epoch == 1  # transient epoch > 0 ...
            assert relay._link._nc is None  # ... while the client is gone

        # Self-heal: the next dial resets the epoch and rebuilds the client.
        with patch(
            "biff.daemon.stores.nats_connector.NatsClient",
            MagicMock(return_value=_live_nc()),
        ):
            await relay._link.ensure_connected()
        assert relay._link._reconnect_epoch == 0
        assert relay._link._nc is not None


class TestTimeoutIdentityGuard:
    """A ``_tracked`` timeout is charged to the client that owned the request.

    A JS/KV request can be pending when keepalive declares its client down and
    ``_ensure_connected`` dials a fresh one — swapping ``self._nc``.  If that
    pending request then times out, the timeout belongs to the *superseded*
    client, not the live one.  Charging it to the new client (and force-closing
    it) tears down a healthy connection (Copilot: tracked-timeout race).
    """

    @pytest.mark.anyio()
    async def test_timeout_on_superseded_client_does_not_reconnect(self) -> None:
        relay, _old_nc = _wedged_relay()

        # Bring the wedge counter to threshold-1 on the current (old) client.
        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

        new_nc = _live_nc()

        async def _swap_then_timeout() -> str:
            # Keepalive declared the old client down; _ensure_connected dialed
            # new_nc while this request was pending.  Now the request times out.
            relay._link._nc = new_nc
            raise TimeoutError

        with pytest.raises(TimeoutError):
            await relay._link.tracked("stream_info", _swap_then_timeout())

        # The timeout belonged to the superseded client: not charged, no
        # reconnect of the live client.
        new_nc.close.assert_not_awaited()
        assert relay._link._nc is new_nc
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

    @pytest.mark.anyio()
    async def test_timeout_on_current_client_still_reconnects(self) -> None:
        # Contrast: when the client is unchanged, threshold timeouts still force
        # a reconnect (existing behavior preserved).
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())

        nc.close.assert_awaited_once()
        assert relay._link._nc is None

    @pytest.mark.anyio()
    async def test_success_on_superseded_client_does_not_clear_live_wedge(
        self,
    ) -> None:
        # Mirror concern: a slow success returning on a superseded client must
        # not clear the live client's wedge latch/counter.
        relay, _old_nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

        new_nc = _live_nc()

        async def _swap_then_ok() -> str:
            relay._link._nc = new_nc
            return "ok"

        assert await relay._link.tracked("stream_info", _swap_then_ok()) == "ok"

        # The success belonged to the superseded client: the live client's
        # wedge counter is untouched.
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

    @pytest.mark.anyio()
    async def test_success_on_current_client_still_clears_wedge(self) -> None:
        # A genuinely-current success still clears the latch and counter.
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert relay._health.consecutive_timeouts > 0

        assert await relay._link.tracked("stream_info", _ok()) == "ok"

        assert relay._link._nc is nc
        assert relay._health.consecutive_timeouts == 0

    @pytest.mark.anyio()
    async def test_keynotfound_on_superseded_client_does_not_clear_live_wedge(
        self,
    ) -> None:
        # A "not found" is proof of server liveness, so _tracked charges it as a
        # success.  But if the raising request belonged to a superseded client,
        # that liveness signal must not clear the live client's wedge latch —
        # the same identity guard the success/timeout paths use (Copilot:
        # tracked-timeout race).
        relay, _old_nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

        new_nc = _live_nc()

        async def _swap_then_keynotfound() -> str:
            relay._link._nc = new_nc
            raise KeyNotFoundError

        with pytest.raises(KeyNotFoundError):
            await relay._link.tracked("kv.get", _swap_then_keynotfound())

        # The liveness signal belonged to the superseded client: the live
        # client's wedge counter is untouched.
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

    @pytest.mark.anyio()
    async def test_keynotfound_on_current_client_still_clears_wedge(self) -> None:
        # Contrast: a KeyNotFoundError on the unchanged client is a live-server
        # answer and still clears the latch and counter.
        relay, nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert relay._health.consecutive_timeouts > 0

        with pytest.raises(KeyNotFoundError):
            await relay._link.tracked("kv.get", _keynotfound())

        assert relay._link._nc is nc
        assert relay._health.consecutive_timeouts == 0


class TestSequentialTrackedRebuildRace:
    """The second of two sequential ``_tracked`` calls must re-anchor.

    ``get_unread_summary`` and ``heartbeat`` each fetch a handle once and then
    issue two sequential ``_tracked`` requests.  If a concurrent loop rebuilds
    ``self._nc`` to a fresh live client during the first request's await, the
    second request must run its awaitable on the *fresh* handle — not on the
    stale one captured earlier.  Otherwise ``owner = self._nc`` reads the fresh
    client while the awaitable runs on the stale one, so a stale-handle timeout
    is misattributed to the healthy client and force-reconnects it.
    """

    @pytest.mark.anyio()
    async def test_get_unread_summary_second_op_reanchors(self) -> None:
        relay, _old_nc = _wedged_relay()

        # Wedge the current (old) client to threshold-1.
        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

        # The fresh, healthy client a concurrent loop installs mid-request.
        new_nc = _live_nc()
        new_js = MagicMock()
        healthy_info = MagicMock()
        healthy_info.state.subjects = {}

        async def _rebuild_then_ok() -> object:
            # A concurrent loop rebuilt the connection during this await.
            relay._link._nc = new_nc
            relay._link._js = new_js
            return healthy_info

        async def _stale_timeout() -> object:
            raise TimeoutError

        async def _fresh_ok() -> object:
            return healthy_info

        # The stale js captured at the top of get_unread_summary: the first op
        # swaps the connection; a second op landing here would time out.
        stale_calls: list[int] = []

        def _stale_stream_info(*_a: object, **_k: object) -> object:
            stale_calls.append(1)
            if len(stale_calls) == 1:
                return _rebuild_then_ok()
            return _stale_timeout()

        def _fresh_stream_info(*_a: object, **_k: object) -> object:
            return _fresh_ok()

        stale_js = MagicMock()
        stale_js.stream_info = _stale_stream_info
        new_js.stream_info = _fresh_stream_info
        relay._link._js = stale_js

        # The second op re-anchors to new_js and completes; without
        # it, the stale-handle timeout force-reconnects the healthy new client.
        await relay.get_unread_summary("kai:tty1")

        new_nc.close.assert_not_awaited()
        assert relay._link._nc is new_nc
        assert relay._link._js is new_js
        assert relay._health.consecutive_timeouts < _WEDGE_FORCE_RECONNECT_THRESHOLD

    @pytest.mark.anyio()
    async def test_heartbeat_second_op_reanchors(self) -> None:
        relay, _old_nc = _wedged_relay()

        for _ in range(_WEDGE_FORCE_RECONNECT_THRESHOLD - 1):
            with pytest.raises(TimeoutError):
                await relay._link.tracked("stream_info", _timeout())
        assert (
            relay._health.consecutive_timeouts == _WEDGE_FORCE_RECONNECT_THRESHOLD - 1
        )

        new_nc = _live_nc()
        new_kv = MagicMock()

        session = UserSession(user="kai", tty="tty1", plan="coding")
        entry = MagicMock()
        entry.value = session.model_dump_json().encode()

        async def _get_then_rebuild() -> object:
            relay._link._nc = new_nc
            relay._link._kv = new_kv
            return entry

        async def _stale_put_timeout() -> object:
            raise TimeoutError

        async def _fresh_put_ok() -> object:
            return MagicMock()

        def _stale_get(*_a: object, **_k: object) -> object:
            return _get_then_rebuild()

        def _stale_put(*_a: object, **_k: object) -> object:
            return _stale_put_timeout()

        def _fresh_put(*_a: object, **_k: object) -> object:
            return _fresh_put_ok()

        stale_kv = MagicMock()
        stale_kv.get = _stale_get
        stale_kv.update = _stale_put
        new_kv.update = _fresh_put
        relay._link._kv = stale_kv

        await relay.heartbeat("kai:tty1")

        new_nc.close.assert_not_awaited()
        assert relay._link._nc is new_nc
        assert relay._link._kv is new_kv

    @pytest.mark.anyio()
    async def test_get_unread_summary_reanchor_provision_failure_propagates(
        self,
    ) -> None:
        # The re-anchor _ensure_connected can raise BucketNotFoundError (a
        # NotFoundError subclass) when a slow-path rebuild hits the
        # js.key_value() fallback.  That is a connection/provisioning failure,
        # not a genuine "0 unread" answer — it must propagate, not be swallowed
        # into a tty_count-only undercount.
        relay, _nc = _wedged_relay()

        tty_subject = relay._subject_for_key("kai:tty1")
        tty_info = MagicMock()
        tty_info.state.subjects = {tty_subject: 3}

        async def _tty_ok() -> object:
            return tty_info

        stale_js = MagicMock()
        stale_js.stream_info = MagicMock(return_value=_tty_ok())

        calls: list[int] = []

        async def _ensure() -> tuple[object, object]:
            calls.append(1)
            if len(calls) == 1:
                return stale_js, MagicMock()
            raise BucketNotFoundError

        with (
            patch.object(relay._link, "ensure_connected", _ensure),
            pytest.raises(BucketNotFoundError),
        ):
            await relay.get_unread_summary("kai:tty1")

    @pytest.mark.anyio()
    async def test_get_unread_summary_second_stream_notfound_still_swallowed(
        self,
    ) -> None:
        # Contrast: a genuine NotFoundError from the *second* stream_info (a
        # missing user stream/subject) legitimately means 0 unread for that
        # inbox and stays swallowed — the summary returns tty_count only.
        relay, _nc = _wedged_relay()

        tty_subject = relay._subject_for_key("kai:tty1")
        tty_info = MagicMock()
        tty_info.state.subjects = {tty_subject: 3}

        async def _tty_ok() -> object:
            return tty_info

        async def _user_notfound() -> object:
            raise NotFoundError

        stale_js = MagicMock()
        stale_js.stream_info = MagicMock(return_value=_tty_ok())
        fresh_js = MagicMock()
        fresh_js.stream_info = MagicMock(return_value=_user_notfound())

        handles = iter([(stale_js, MagicMock()), (fresh_js, MagicMock())])

        async def _ensure() -> tuple[object, object]:
            return next(handles)

        with patch.object(relay._link, "ensure_connected", _ensure):
            summary = await relay.get_unread_summary("kai:tty1")

        assert summary.count == 3
        assert relay._health.consecutive_timeouts < _WEDGE_FORCE_RECONNECT_THRESHOLD


class TestCallbackGenerationGuard:
    """Stale lifecycle callbacks from a superseded client must not touch state.

    The connection callbacks (``_on_disconnect``/``_on_closed``) null
    ``self._nc`` and the cached handles.  ``_force_reconnect`` closes the
    wedged client and the next ``_ensure_connected`` dials a fresh one, so the
    OLD client's callbacks can still fire asynchronously.  A per-connection
    generation token makes a stale callback a no-op — it must never clear the
    handles of the LIVE connection.
    """

    @staticmethod
    def _connect() -> MagicMock:
        return MagicMock(side_effect=_fresh_nc)

    @pytest.mark.anyio()
    async def test_stale_callbacks_do_not_null_live_connection(self) -> None:
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect()
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()  # client A, generation 1
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_disconnect_a = stored.connect.await_args.kwargs["disconnected_cb"]
            on_closed_a = stored.connect.await_args.kwargs["closed_cb"]

            # Supersede A with a fresh client B (force reconnect + rebuild).
            await relay._link._force_reconnect(relay._link._reconnect_epoch)
            js_b, kv_b, names_b = MagicMock(), MagicMock(), MagicMock()
            relay._link._provision = AsyncMock(return_value=(js_b, kv_b, names_b))  # type: ignore[method-assign]
            await relay._link.ensure_connected()  # client B, generation 2
            client_b = relay._link._nc
            assert client_b is not None

            # A's stale callbacks fire late — must be no-ops for B.
            await on_closed_a()
            await on_disconnect_a()

        assert relay._link._nc is client_b
        assert relay._link._js is js_b
        assert relay._link._kv is kv_b
        assert relay._link._names_kv is names_b

    @pytest.mark.anyio()
    async def test_current_close_callback_still_clears(self) -> None:
        # The legitimate case must keep working: a close of the CURRENT client
        # invalidates its _nc and handles.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect()
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()
            assert relay._link._cached_handles() is not None
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_closed = stored.connect.await_args.kwargs["closed_cb"]
            await on_closed()

        assert relay._link._nc is None
        assert relay._link._js is None
        assert relay._link._kv is None
        assert relay._link._names_kv is None

    @pytest.mark.anyio()
    async def test_current_disconnect_callback_still_clears_handles(self) -> None:
        # A disconnect of the CURRENT client invalidates handles (DES-029) but
        # keeps _nc so nats-py's reconnect can rebuild on the same client.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect()
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_disconnect = stored.connect.await_args.kwargs["disconnected_cb"]
            await on_disconnect()

        assert relay._link._js is None
        assert relay._link._kv is None
        assert relay._link._names_kv is None
        assert relay._link._nc is not None

    @pytest.mark.anyio()
    async def test_stale_error_callback_no_ops(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # A superseded client's error_cb must not log — it would blame the live
        # connection for a dead client's error (Copilot: ungeneration-guarded
        # error_cb).
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect()
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()  # client A, generation 1
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_error_a = stored.connect.await_args.kwargs["error_cb"]

            await relay._link._force_reconnect(relay._link._reconnect_epoch)
            relay._link._provision = AsyncMock(  # type: ignore[method-assign]
                return_value=(MagicMock(), MagicMock(), MagicMock())
            )
            await relay._link.ensure_connected()  # client B, generation 2

            caplog.set_level(logging.INFO, logger=_LOGGER_NAME)
            await on_error_a(RuntimeError("boom from superseded client"))

        # error_cb logs at INFO (transient, auto-recovering), so
        # filter by the error message to skip benign "Connected"/"Reconnected"
        # INFO lines the setup emits.
        errors = [
            r
            for r in caplog.records
            if r.name == _LOGGER_NAME and "NATS error" in r.getMessage()
        ]
        assert errors == [], "a superseded client's error_cb must no-op"

    @pytest.mark.anyio()
    async def test_current_error_callback_still_logs(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The current generation's error_cb still logs the error.
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        connect = self._connect()
        relay._link._provision = AsyncMock(  # type: ignore[method-assign]
            return_value=(MagicMock(), MagicMock(), MagicMock())
        )
        with patch("biff.daemon.stores.nats_connector.NatsClient", connect):
            await relay._link.ensure_connected()
            stored = relay._link._nc
            assert isinstance(stored, MagicMock)
            assert stored.connect.await_args is not None
            on_error = stored.connect.await_args.kwargs["error_cb"]

            caplog.set_level(logging.INFO, logger=_LOGGER_NAME)
            await on_error(RuntimeError("boom"))

        # INFO, not ERROR: transient, auto-recovering — file only.
        errors = [
            r
            for r in caplog.records
            if r.levelno == logging.INFO
            and r.name == _LOGGER_NAME
            and "RuntimeError" in r.getMessage()
        ]
        assert len(errors) == 1
        assert errors[0].exc_info is None
        assert "boom" not in errors[0].getMessage()


class TestNamesBucketHandle:
    """The names bucket handle must exist once a connection is open."""

    @pytest.mark.anyio()
    async def test_a_connection_without_a_names_bucket_is_a_connect_error(
        self,
    ) -> None:
        relay = NatsRelay(url="tls://fake:4222", repo_name="test")
        with (
            patch.object(relay._link, "ensure_connected", AsyncMock()),
            pytest.raises(RelayConnectError, match="names bucket"),
        ):
            await relay._link.ensure_names_kv()
