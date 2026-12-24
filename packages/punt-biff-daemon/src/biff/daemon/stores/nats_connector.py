"""Dial a NATS server for a relay, provision it, and hold the handles."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Self

from nats.aio.client import DEFAULT_CONNECT_TIMEOUT, Client as NatsClient

from biff.daemon.stores.nats_connection import NatsSupport
from biff.wire.fault import Fault
from biff.wire.models import RelayAuth, RelayConnectError
from biff.wire.scrub import Scrub

if TYPE_CHECKING:
    from nats.js.client import JetStreamContext
    from nats.js.kv import KeyValue

    from biff.daemon.stores.nats_health import ConnectionHealth
    from biff.daemon.stores.nats_provision import NatsProvision

__all__ = ["NatsConnector", "NatsTarget"]

_CONNECT_PROVISION_TIMEOUT = 20.0  # bound JetStream/KV provisioning so a
# disconnected connection can't hold the connect lock forever and wedge every
# relay caller
_INITIAL_CONNECT_TIMEOUT = 5

# Keepalive tuning so a half-open connection (socket up, server not
# responding) is detected in ~60-80s, not the nats-py default of 240s.
# Detection latency is roughly ``_PING_INTERVAL *
# _MAX_OUTSTANDING_PINGS`` (20*3 = ~60s), and up to one interval higher
# (~80s) because nats-py trips only when the outstanding-PING count
# *exceeds* the max.  nats-py defaults are
# ping_interval=120s / max_outstanding_pings=2 → ~240s, during which every
# JetStream/KV request times out and biffd's ArrivalPoll + heartbeat crash-loop on
# ``nats: timeout`` with no recovery.  Prompt ping detection fires nats-py's
# own reconnect, which invalidates cached handles (DES-029) and rebuilds them.
_PING_INTERVAL = 20  # seconds between client→server PINGs
_MAX_OUTSTANDING_PINGS = 3  # unanswered PINGs before the conn is declared dead
# Never give up reconnecting: a bounded attempt count (nats-py default 60)
# lets a prolonged outage strand the MCP server permanently.  Infinite
# reconnect keeps the persistent connection (DES-019) alive across any outage;
# ``_on_reconnect`` + handle invalidation restore service when the server
# returns.  ``_on_closed`` still fires on explicit close.
_MAX_RECONNECT_ATTEMPTS = -1  # infinite
_RECONNECT_TIME_WAIT = 2  # initial wait in seconds
_MAX_RECONNECT_WAIT = 30


@dataclass(frozen=True, slots=True)
class NatsTarget:
    """Where and as whom a relay connects; fixed for the life of the relay."""

    url: str
    auth: RelayAuth | None = field(repr=False)  # None: connect anonymously
    name: str
    # An explicit operator opt-in, never inferred from the URL: a TLS-terminating
    # proxy needs the ClientHello first, but a native-TLS nats-server (also
    # ``tls://``) must not get it.
    tls_handshake_first: bool


class NatsConnector:
    """Dial a NATS server, provision it, and hold the live client and handles.

    The base of :class:`~biff.daemon.stores.nats_link.NatsLink`, which adds the
    wedge recovery.  All infrastructure (the KV buckets and the streams) is
    provisioned lazily on the first call to :meth:`ensure_connected`; repeated
    calls are idempotent.
    """

    # No __slots__: tests replace the methods that stand for the network on the
    # instance.

    _target: NatsTarget
    _provisioner: NatsProvision
    _health: ConnectionHealth
    _setup: NatsSupport
    _nc: NatsClient | None
    _js: JetStreamContext | None
    _kv: KeyValue | None
    _names_kv: KeyValue | None
    # Whether the optional wtmp (session history) stream was provisioned.
    _wtmp_available: bool
    # Set only by close() -- the permanent "the session is ending" state; a wedge
    # teardown leaves it unset, so the next call redials.  Checked by
    # live_nc_or_reconnect so a wake poke arriving after close() cannot resurrect
    # a client nothing owns or will ever close.
    _closed: bool
    _connect_lock: asyncio.Lock
    # Monotonic per-dial token.  Each new client dialed in ``_open_connection``
    # bumps it; the connection callbacks capture the value in force at their
    # registration and no-op when it no longer matches, so a superseded client's
    # late callback cannot mutate state for the live connection.
    _generation: int
    # Per-client counter of nats-py's *transparent* same-object reconnects
    # (``reconnected_cb``).  Where ``_generation`` counts fresh dials,
    # ``_reconnect_epoch`` counts in-place reconnects that leave the client
    # object -- and ``_generation`` -- unchanged.  The pair is the complete
    # identity of the live transport: a force-reconnect whose gate observed an
    # earlier epoch is a no-op against a client that has since healed itself in
    # place (``nats-relay.tex`` ``reconnectEpoch`` / ``StaleForceTeardown``).
    _reconnect_epoch: int

    def __new__(
        cls,
        target: NatsTarget,
        provisioner: NatsProvision,
        health: ConnectionHealth,
        setup: NatsSupport,
    ) -> Self:
        """Create a connector for *target*; it dials on the first call that needs it."""
        self = super().__new__(cls)
        self._target = target
        self._provisioner = provisioner
        self._health = health
        self._setup = setup
        self._nc = None
        self._js = None
        self._kv = None
        self._names_kv = None
        self._wtmp_available = False
        self._closed = False
        self._connect_lock = asyncio.Lock()
        self._generation = 0
        self._reconnect_epoch = 0
        return self

    @property
    def wtmp_available(self) -> bool:
        """Whether session history is kept; ``False`` until provisioned."""
        return self._wtmp_available

    async def ensure_connected(self) -> tuple[JetStreamContext, KeyValue]:
        """Lazily connect and provision infrastructure.

        Reuses an existing NATS connection if available.  Only creates a
        new connection when none exists or the previous one was closed.

        Rejects a terminally-closed relay in two places, not one: the
        fast-path check below fails immediately for the common case (no
        connection attempt racing at all); the check again inside
        ``_connect_lock`` is the one that actually matters, closing a race
        ``close()`` also serializes on the same lock to win: whichever
        of a concurrent ``close()``/``ensure_connected()`` pair acquires
        the lock first runs to completion before the other proceeds,
        so a reconnect that was already in flight when ``close()`` arrives
        finishes and is torn down cleanly by ``close()`` afterward, while
        a reconnect that arrives after (or blocks behind) ``close()`` sees
        ``_closed`` before it can install a new client — either way, no
        client the relay does not intend to own is ever left standing.
        """
        if self._closed:
            raise self._closed_error()
        # Lock-free fast path: return cached handles if connection is alive.
        cached = self._cached_handles()
        if cached is not None:
            return cached

        # Slow path: serialize connection creation to prevent concurrent
        # callers from each creating a separate NATS connection (DES-029) —
        # and, as of the _closed check below, to prevent a concurrent
        # close() from losing this race.
        async with self._connect_lock:
            if self._closed:
                raise self._closed_error()
            # Double-check after acquiring the lock — another caller may
            # have already reconnected while we waited.
            cached = self._cached_handles()
            if cached is not None:
                return cached
            # Connection died or never existed — clear stale handles.
            self._js = None
            self._kv = None
            return await self._open_connection()

    def _cached_handles(
        self,
    ) -> tuple[JetStreamContext, KeyValue] | None:
        """Return cached handles if connection is alive, else None."""
        js, kv = self._js, self._kv
        if (
            self._available_client(self._nc) is not None
            and js is not None
            and kv is not None
            and self._names_kv is not None
        ):
            return js, kv
        return None

    @staticmethod
    def _available_client(nc: NatsClient | None) -> NatsClient | None:
        """Fail a request promptly while nats-py restores its subscriptions."""
        if nc is None or nc.is_closed:
            return None
        if not nc.is_connected:
            raise RelayConnectError("Relay is reconnecting")
        return nc

    def _back_off(self) -> None:
        """Set nats-py's delay before it selects the server again."""
        nc = self._nc
        if nc is not None and not nc.is_connected and not nc.is_closed:
            wait = nc.options["reconnect_time_wait"]
            nc.options["reconnect_time_wait"] = min(2 * wait, _MAX_RECONNECT_WAIT)

    @staticmethod
    def _closed_error() -> ConnectionError:
        """Return the error of a call on a connection ``close()`` has ended."""
        return ConnectionError("NatsRelay is closed")

    def _connection_callbacks(
        self, generation: int
    ) -> dict[str, Callable[..., Awaitable[None]]]:
        """Return the nats-py lifecycle callbacks bound to *generation*.

        A callback mutates connection state only while ``self._generation``
        still equals *generation*.  When a force-reconnect closes a wedged
        client and the next dial stores a fresh one, the old client's callbacks
        keep firing asynchronously; the generation check makes each a no-op so
        a superseded client can never null ``self._nc`` or the handles of the
        live connection.
        """

        async def _on_disconnect() -> None:
            if self._generation != generation:
                return  # stale callback from a superseded client
            # Health tracker owns the log line (with connection lifetime).
            self._health.record_disconnected()
            # Proactively invalidate cached handles so the next tool call
            # reconnects instead of using stale JetStream/KV refs (DES-029).
            self._js = self._kv = self._names_kv = None

        async def _on_reconnect() -> None:
            if self._generation != generation:
                return  # stale callback from a superseded client
            # Health tracker owns the log line (with recovery latency).
            self._health.record_reconnected()
            if self._nc is not None:
                self._nc.options["reconnect_time_wait"] = _RECONNECT_TIME_WAIT
            self._setup.finish("recovered")
            # A transparent same-object reconnect completed: advance the epoch
            # so a force-reconnect whose gate observed the earlier value skips
            # the now-healed client (nats-relay.tex Reconnect).  The
            # client object and _generation are unchanged — nats-py reconnects
            # in place — so the epoch is the only signal that this happened.
            self._reconnect_epoch += 1

        async def _on_closed() -> None:
            if self._generation != generation:
                return  # stale callback from a superseded client
            # nats-py gave up reconnecting (or the connection closed).  Drop
            # the client so the next ensure_connected builds a fresh one
            # instead of reusing a dead connection.
            self._health.record_closed()
            self._setup.finish("closed")
            self._nc = self._js = self._kv = self._names_kv = None

        async def _on_error(exc: Exception) -> None:
            if self._generation != generation:
                return  # stale callback from a superseded client
            self._setup.record(exc)
            self._back_off()

        return {
            "disconnected_cb": _on_disconnect,
            "reconnected_cb": _on_reconnect,
            "closed_cb": _on_closed,
            "error_cb": _on_error,
        }

    async def _dial(self) -> NatsClient:
        """Call ``nats.connect()``, raising a redacted error on failure.

        ``auth_kwargs`` is a plain dict holding the raw token/seed/creds
        value once ``RelayAuth.as_nats_kwargs`` expands it into it --
        unlike ``RelayAuth`` itself, this dict has no ``repr=False``
        protection. ``raise ... from None`` inside an ``except`` clause
        does NOT prevent the raw exception (and the traceback frame
        holding this dict) from staying reachable via the new exception's
        ``__context__`` -- ``from None`` only suppresses *display* of the
        chain, it does not clear ``__context__``. The structural fix used
        here is to never raise while an exception is still being handled:
        the ``except`` clause only records the failure kind, the
        ``finally`` clause empties the dict, and the redacted
        ``RelayConnectError`` is raised only after both complete --
        verified empirically that this yields
        ``RelayConnectError().__context__ is None``, not merely
        display-suppressed.
        """
        target = self._target
        auth_kwargs = target.auth.as_nats_kwargs() if target.auth is not None else {}
        fault = Fault.recording_kind()
        nc = NatsClient()
        connected = False
        callbacks = self._connection_callbacks(self._generation)
        try:
            with fault:
                await nc.connect(
                    target.url,
                    name=target.name,
                    ping_interval=_PING_INTERVAL,
                    max_outstanding_pings=_MAX_OUTSTANDING_PINGS,
                    max_reconnect_attempts=1,
                    reconnect_time_wait=0,
                    connect_timeout=_INITIAL_CONNECT_TIMEOUT,
                    allow_reconnect=False,
                    pending_size=0,  # never queue offline publishes for reconnect
                    disconnected_cb=callbacks["disconnected_cb"],
                    reconnected_cb=callbacks["reconnected_cb"],
                    closed_cb=callbacks["closed_cb"],
                    error_cb=callbacks["error_cb"],
                    token=auth_kwargs.get("token"),
                    nkeys_seed=auth_kwargs.get("nkeys_seed"),
                    user_credentials=auth_kwargs.get("user_credentials"),
                    tls_handshake_first=target.tls_handshake_first,
                )
                connected = True
                nc.options.update(
                    allow_reconnect=True,
                    connect_timeout=DEFAULT_CONNECT_TIMEOUT,
                    max_reconnect_attempts=_MAX_RECONNECT_ATTEMPTS,
                    reconnect_time_wait=_RECONNECT_TIME_WAIT,
                )
            # Only the exception kind is kept, never the exception: its frame
            # holds auth_kwargs, which a later raise would expose via __context__.
            if fault.kind is not None:
                self._setup.finish("failed", fault.kind)
        finally:
            auth_kwargs.clear()
            if not connected:
                with suppress(Exception):
                    await NatsSupport.close(nc)
        if fault.kind is not None:
            host = Scrub.relay_url(target.url)
            raise RelayConnectError(f"Relay connection failed: {host}")
        self._setup.finish("recovered")
        return nc

    async def _provision(
        self, nc: NatsClient
    ) -> tuple[JetStreamContext, KeyValue, KeyValue]:
        """Provision the streams and buckets on *nc* and record whether wtmp exists.

        Run under a timeout by :meth:`_open_connection` so a disconnected
        connection cannot block relay callers indefinitely.
        """
        js, kv, names_kv = await self._provisioner.provision(nc)
        self._wtmp_available = await self._provisioner.provision_wtmp(js)
        return js, kv, names_kv

    async def _discard_failed_client(self, nc: NatsClient) -> None:
        """Leave an installed client to recover if provisioning lost its socket."""
        if self._nc is nc and not nc.is_connected:
            return
        await NatsSupport.close(nc)
        self._nc = self._js = self._kv = self._names_kv = None

    async def _open_connection(self) -> tuple[JetStreamContext, KeyValue]:
        """Create a new NATS connection and provision infrastructure.

        Must be called while holding ``_connect_lock``.
        """
        nc = self._available_client(self._nc)
        is_new_connection = nc is None
        if nc is None:
            # Capture this dial's generation.  A callback belongs to the
            # current client only while ``self._generation`` still equals the
            # value it closed over; a superseded client's late callback finds a
            # newer generation and no-ops.
            self._generation += 1
            # A fresh client has undergone no in-place reconnects; reset the
            # epoch so it counts reconnects on *this* client only (nats-relay.tex
            # invariant connState in {disconnected, closed} => reconnectEpoch=0).
            self._reconnect_epoch = 0
            nc = await self._dial()

        provision_start = time.monotonic()
        try:
            # Bound provisioning: a disconnected/reconnecting connection
            # (is_closed is False, is_connected is False) lets JetStream/KV
            # calls block forever while we hold _connect_lock, wedging every
            # relay caller.  Time it out so the lock is always
            # released and callers get an error instead of hanging.
            js, kv, names_kv = await asyncio.wait_for(
                self._provision(nc), timeout=_CONNECT_PROVISION_TIMEOUT
            )
        except (Exception, asyncio.CancelledError) as exc:
            if isinstance(exc, TimeoutError):
                self._health.record_provision_timeout(_CONNECT_PROVISION_TIMEOUT)
            # Tear the connection down so the next call reconnects fresh
            # instead of reusing a wedged/half-open one.  Catches
            # ``asyncio.CancelledError`` too (a ``BaseException``, not an
            # ``Exception``): an outer ``asyncio.timeout()``/cancellation
            # (e.g. ``live_nc_or_reconnect``'s bounded fall-through) landing
            # here while ``provision`` is in flight must not skip this
            # cleanup — a plain ``except Exception`` lets the cancellation
            # fall straight through, leaking ``nc`` un-closed and leaving
            # it neither installed on ``self._nc`` nor reachable to close
            # later.  Re-raising after cleanup preserves cancellation
            # semantics; ``asyncio.timeout()``'s own ``__aexit__`` converts
            # it to ``TimeoutError`` at its boundary as usual.
            await self._discard_failed_client(nc)
            raise

        self._nc, self._js, self._kv, self._names_kv = nc, js, kv, names_kv
        provision_ms = (time.monotonic() - provision_start) * 1000
        self._health.record_connected(provision_ms, is_new_connection=is_new_connection)
        return js, kv
