"""The connection of a NATS relay: dial, provision, track, recover."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from typing import TYPE_CHECKING

from nats.aio.client import DEFAULT_CONNECT_TIMEOUT, Client as NatsClient
from nats.js.errors import (
    BucketNotFoundError,
    KeyNotFoundError,
    NotFoundError,
)

from biff.daemon.stores.nats_connection import NatsSupport
from biff.daemon.stores.nats_missing import MissingStore
from biff.daemon.stores.nats_provision import NatsProvision
from biff.wire.models import RelayAuth, RelayConnectError
from biff.wire.scrub import Scrub

if TYPE_CHECKING:
    from nats.js.client import JetStreamContext
    from nats.js.kv import KeyValue

    from biff.daemon.stores.nats_health import ConnectionHealth

__all__ = ["NatsLink"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")

_CONNECT_PROVISION_TIMEOUT = 20.0  # bound JetStream/KV provisioning so a
# disconnected connection can't hold _connect_lock forever and wedge every
# relay caller
_INITIAL_CONNECT_TIMEOUT = 5
_NOTIFY_RECONNECT_TIMEOUT = 3.0  # bound _live_nc_or_reconnect's fall-through
# dial+provision (_CONNECT_PROVISION_TIMEOUT=20s) so a best-effort wake poke
# stays best-effort — deliver() already published durably by the time this
# runs, so the poke must never sit and wait on a cold reconnect.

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
_RECONNECT_TIME_WAIT = 2  # seconds between reconnect attempts (nats-py default)

# Proactive wedge detection.  A half-open connection (socket up,
# server unresponsive) makes every JS/KV request raise ``nats: timeout``.
# The keepalive path (DES-041) recovers in ~60-80s; the proactive detector
# beats it by tearing the connection down after this many *consecutive*
# runtime timeouts on a still-connected socket, so the next
# ``_ensure_connected`` dials a fresh client.  Each timed-out request blocks
# for the nats-py JetStream request timeout (5s), so the detection bound is
# ``_WEDGE_FORCE_RECONNECT_THRESHOLD * 5s`` = ~15s — 4-5x faster than
# keepalive.  Three consecutive failures (not one) are required: a single slow
# request is one timeout that a following success clears, and three independent
# failed round-trips (~15s of sustained unresponsiveness) cannot be a transient
# blip.  This mirrors the keepalive's own "3 missed PINGs" wedge criterion.
_WEDGE_FORCE_RECONNECT_THRESHOLD = 3


class NatsLink(NatsProvision):
    """The one NATS connection of a relay, and the handles provisioned on it.

    A mixin of the relay: it needs the relay's URL, credentials and resource
    names, declared below and set by the relay.  All infrastructure (the KV
    buckets and the streams) is provisioned lazily on the first call to
    :meth:`_ensure_connected`; repeated calls are idempotent.
    """

    # No __slots__: this mixin rebinds the relay's connection state, which
    # the final relay class owns, so the names cannot be declared empty here.

    _url: str
    _auth: RelayAuth | None
    _tls_handshake_first: bool
    _name: str
    _nc: NatsClient | None
    _js: JetStreamContext | None
    _kv: KeyValue | None
    _names_kv: KeyValue | None
    # Set only by close() -- the permanent "the session is ending" state; a wedge
    # teardown leaves it unset, so the next call redials.  Checked by
    # _live_nc_or_reconnect so a wake poke arriving after close() cannot resurrect
    # a client nothing owns or will ever close.
    _closed: bool
    _connect_lock: asyncio.Lock
    _health: ConnectionHealth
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
    _missing: MissingStore

    def _cached_handles(
        self,
    ) -> tuple[JetStreamContext, KeyValue] | None:
        """Return cached handles if connection is alive, else None."""
        js, kv, nc, names_kv = self._js, self._kv, self._nc, self._names_kv
        if (
            js is not None
            and kv is not None
            and names_kv is not None
            and nc is not None
            and not nc.is_closed
        ):
            return js, kv
        return None

    def _raise_if_closed(self) -> None:
        """Raise if :meth:`close` has already been called on this relay."""
        if self._closed:
            msg = "NatsRelay is closed"
            raise ConnectionError(msg)

    async def _ensure_connected(self) -> tuple[JetStreamContext, KeyValue]:
        """Lazily connect and provision infrastructure.

        Reuses an existing NATS connection if available.  Only creates a
        new connection when none exists or the previous one was closed.

        Rejects a terminally-closed relay in two places, not one: the
        fast-path check below fails immediately for the common case (no
        connection attempt racing at all); the check again inside
        ``_connect_lock`` is the one that actually matters, closing a race
        :meth:`close` also serializes on the same lock to win: whichever
        of a concurrent ``close()``/``_ensure_connected()`` pair acquires
        the lock first runs to completion before the other proceeds,
        so a reconnect that was already in flight when ``close()`` arrives
        finishes and is torn down cleanly by ``close()`` afterward, while
        a reconnect that arrives after (or blocks behind) ``close()`` sees
        ``_closed`` before it can install a new client — either way, no
        client the relay does not intend to own is ever left standing.
        """
        self._raise_if_closed()
        # Lock-free fast path: return cached handles if connection is alive.
        cached = self._cached_handles()
        if cached is not None:
            return cached

        # Slow path: serialize connection creation to prevent concurrent
        # callers from each creating a separate NATS connection (DES-029) —
        # and, as of the _closed check below, to prevent a concurrent
        # close() from losing this race.
        async with self._connect_lock:
            self._raise_if_closed()
            # Double-check after acquiring the lock — another caller may
            # have already reconnected while we waited.
            cached = self._cached_handles()
            if cached is not None:
                return cached
            # Connection died or never existed — clear stale handles.
            self._js = None
            self._kv = None
            return await self._open_connection()

    async def _tracked[T](self, operation: str, awaitable: Awaitable[T]) -> T:
        """Await a runtime JS/KV request, feeding connection-health diagnostics.

        On ``nats: timeout`` the wedge onset is recorded once (with transport
        state) before re-raising, so callers see identical behavior.  On
        success any active wedge is cleared with a single recovery line.
        This is the choke point every hot-loop relay method routes its
        primary request through, so onset/recovery is logged once — never
        once per ArrivalPoll pass.

        Health accounting is charged to the client that *owned* the request,
        captured before the await.  If keepalive declares that client down and
        ``_ensure_connected`` dials a fresh one while the request is pending,
        ``self._nc`` no longer matches ``owner`` when the request settles.  A
        timeout or success on a superseded client is then a no-op for the live
        connection — it must never force-reconnect a healthy client nor clear
        the live client's wedge latch (Copilot: tracked-timeout race).
        """
        # INVARIANT: callers fetch the handle via ``_ensure_connected()``
        # immediately before each ``_tracked``, with no ``await`` in between —
        # so ``owner = self._nc`` at entry is the connection the awaitable runs
        # on.  ``owner`` is the attribution token for the request; an ``await``
        # in that gap could let a concurrent rebuild swap ``self._nc`` while the
        # awaitable still runs on the stale handle, so a timeout on that handle
        # would be misattributed to the fresh client and could spuriously
        # force-reconnect it.  Sites issuing two sequential ``_tracked`` calls
        # (``get_unread_summary``, ``heartbeat``) re-fetch the handle before the
        # second one to preserve this.
        owner = self._nc
        self._health.record_attempt()
        try:
            result = await awaitable
        except TimeoutError:
            # Unconditional: a real timeout counts toward the measurable
            # rate regardless of which client owns the wedge episode below.
            self._health.record_timeout_attempt()
            if self._nc is owner:
                is_connected = owner is not None and owner.is_connected
                self._health.record_timeout(operation, is_connected=is_connected)
                # Proactive wedge recovery: only on a still-connected
                # socket — if nats-py's keepalive already declared the connection
                # down (is_connected False), it owns the reconnect.
                if is_connected and self._health.should_force_reconnect(
                    _WEDGE_FORCE_RECONNECT_THRESHOLD
                ):
                    # Capture the reconnect epoch at the gate (with the owner
                    # identity above): if a transparent reconnect completes on
                    # the same client before _force_reconnect re-checks under
                    # the lock, the epoch advances and the teardown is skipped —
                    # the wedge already healed (nats-relay.tex StaleForceTeardown).
                    # No await separates this from the gate decision,
                    # so self._reconnect_epoch is the gate-time value.
                    await self._force_reconnect(self._reconnect_epoch)
            raise
        except (KeyNotFoundError, BucketNotFoundError, NotFoundError):
            # A "not found" is the server answering — proof of liveness.
            # Record success so last_ok/wedge counters stay accurate, then
            # re-raise so callers see identical behavior.  Do NOT treat other
            # errors (NoRespondersError, connection faults) as success.
            if self._nc is owner:
                self._health.record_success()
                self._setup.finish("recovered")
            raise
        if self._nc is owner:
            self._health.record_success()
            self._setup.finish("recovered")
        return result

    async def _force_reconnect(self, gate_epoch: int) -> None:
        """Tear down a half-open connection so the next call rebuilds it fresh.

        Fired by :meth:`_tracked` after ``_WEDGE_FORCE_RECONNECT_THRESHOLD``
        consecutive runtime timeouts on a still-connected socket — the
        half-open signature (DES-041).  Rather than wait out the
        ~60-80s keepalive floor, close the socket and clear the cached handles;
        the next :meth:`_ensure_connected` dials a fresh client.

        Serialised on ``_connect_lock`` against concurrent rebuilds
        (``_ensure_connected`` / ``_open_connection`` / ``close``
        all hold it — a race with any of them is now
        prevented by the lock itself, not merely handled after the fact
        by idempotence).  ``_tracked`` requests never run under that
        lock, so acquiring it here cannot deadlock.  The wedged client is
        still captured before the lock and re-checked under it, since a
        rebuild or close can still have replaced or cleared
        ``self._nc`` while this call waited its turn for the lock — a
        mismatch there is a no-op — it never tears down a freshly built
        connection.  The re-check also skips a client that
        stopped being connected while we waited for the lock: if nats-py's own
        keepalive flipped it to reconnecting after the ``_tracked`` gate saw it
        connected, that reconnect owns recovery — do not tear it down.

        The under-lock guard has two conjuncts, the complete transport identity
        ``(generation, reconnectEpoch)`` (``nats-relay.tex``): force-close only
        when *(i)* the client object is unchanged (``self._nc is wedged`` — the
        DES-042 generation guard) *and* *(ii)* the reconnect epoch is unchanged
        since the gate observed it (``self._reconnect_epoch == gate_epoch``).
        If *either* advanced — a full redial bumped the object, or a transparent
        same-object reconnect bumped the epoch — the wedge already healed and
        the teardown is skipped.  The epoch conjunct closes the race where,
        between the gate and this re-check, nats-py can complete a transparent
        reconnect on the same client, leaving ``is_connected`` true exactly as
        it was when wedged; only the advanced epoch distinguishes the healed
        client from a still-wedged one, so tearing it down here would kill a
        healthy client.
        """
        wedged = self._nc
        if wedged is None or wedged.is_closed:
            return
        async with self._connect_lock:
            if (
                self._nc is not wedged
                or wedged.is_closed
                or not wedged.is_connected
                or self._reconnect_epoch != gate_epoch
            ):
                return
            logger.info(
                "NATS wedge confirmed after %d timed-out requests — forcing reconnect",
                _WEDGE_FORCE_RECONNECT_THRESHOLD,
            )
            await NatsSupport.close(wedged)
            self._nc = self._js = self._kv = self._names_kv = None
            # Discarding the client resets the epoch: a counter of reconnects on
            # the current client is meaningless once there is no current client
            # (nats-relay.tex: ForceReconnect sets reconnectEpoch' = 0, and the
            # invariant connState in {disconnected, closed} => reconnectEpoch=0).
            self._reconnect_epoch = 0

    def _connection_callbacks(
        self, generation: int
    ) -> dict[str, Callable[..., Awaitable[None]]]:
        """Return the nats-py lifecycle callbacks bound to *generation*.

        A callback mutates connection state only while ``self._generation``
        still equals *generation*.  When ``_force_reconnect`` closes a wedged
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
            # the client so the next _ensure_connected builds a fresh one
            # instead of reusing a dead connection.
            self._health.record_closed()
            self._setup.finish("closed")
            self._nc = self._js = self._kv = self._names_kv = None

        async def _on_error(exc: Exception) -> None:
            if self._generation != generation:
                return  # stale callback from a superseded client
            self._setup.record(exc)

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
        auth_kwargs = self._auth.as_nats_kwargs() if self._auth is not None else {}
        error_kind: str | None = None
        nc = NatsClient()
        connected = False
        callbacks = self._connection_callbacks(self._generation)
        try:
            await nc.connect(
                self._url,
                name=self._name,
                ping_interval=_PING_INTERVAL,
                max_outstanding_pings=_MAX_OUTSTANDING_PINGS,
                max_reconnect_attempts=1,
                reconnect_time_wait=0,
                connect_timeout=_INITIAL_CONNECT_TIMEOUT,
                allow_reconnect=False,
                disconnected_cb=callbacks["disconnected_cb"],
                reconnected_cb=callbacks["reconnected_cb"],
                closed_cb=callbacks["closed_cb"],
                error_cb=callbacks["error_cb"],
                token=auth_kwargs.get("token"),
                nkeys_seed=auth_kwargs.get("nkeys_seed"),
                user_credentials=auth_kwargs.get("user_credentials"),
                # An explicit operator opt-in, never inferred from the URL: a
                # TLS-terminating proxy needs the ClientHello first, but a
                # native-TLS nats-server (also ``tls://``) must not get it.
                tls_handshake_first=self._tls_handshake_first,
            )
            connected = True
            nc.options.update(
                allow_reconnect=True,
                connect_timeout=DEFAULT_CONNECT_TIMEOUT,
                max_reconnect_attempts=_MAX_RECONNECT_ATTEMPTS,
                reconnect_time_wait=_RECONNECT_TIME_WAIT,
            )
        except Exception as exc:  # noqa: BLE001 — boundary: record only the
            # exception kind here; never re-raise exc itself, or its frame
            # (holding auth_kwargs) becomes reachable via __context__.
            error_kind = type(exc).__name__
            self._setup.finish("failed", error_kind)
        finally:
            auth_kwargs.clear()
            if not connected:
                with suppress(Exception):
                    await NatsSupport.close(nc)
        if error_kind is not None:
            host = Scrub.relay_url(self._url)
            raise RelayConnectError(f"Relay connection failed: {host}")
        self._setup.finish("recovered")
        return nc

    async def _open_connection(self) -> tuple[JetStreamContext, KeyValue]:
        """Create a new NATS connection and provision infrastructure.

        Must be called while holding ``_connect_lock``.
        """
        nc = self._nc
        is_new_connection = False
        if nc is None or nc.is_closed:
            is_new_connection = True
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
            # (e.g. ``_live_nc_or_reconnect``'s bounded fall-through) landing
            # here while ``_provision`` is in flight must not skip this
            # cleanup — a plain ``except Exception`` lets the cancellation
            # fall straight through, leaking ``nc`` un-closed and leaving
            # it neither installed on ``self._nc`` nor reachable to close
            # later.  Re-raising after cleanup preserves cancellation
            # semantics; ``asyncio.timeout()``'s own ``__aexit__`` converts
            # it to ``TimeoutError`` at its boundary as usual.
            await NatsSupport.close(nc)
            self._nc = self._js = self._kv = self._names_kv = None
            raise

        self._nc, self._js, self._kv, self._names_kv = nc, js, kv, names_kv
        provision_ms = (time.monotonic() - provision_start) * 1000
        self._health.record_connected(provision_ms, is_new_connection=is_new_connection)
        return js, kv

    @property
    def connection_generation(self) -> int:
        """Monotonic per-dial token — bumps once per *new* client.

        Advances only when :meth:`_open_connection` dials a fresh
        ``nats.connect`` (a client replacement after ``_force_reconnect``
        or ``_on_closed``); nats-py's in-place keepalive reconnect reuses
        the same client and leaves it unchanged.  Core-NATS subscribers
        (the always-on talk SUB) compare against this to tell a client
        replacement — which orphans their subscription on the closed
        client and must be re-established — from a transparent reconnect,
        which replays every SUB (``nats-relay.tex`` ``subGen``).
        """
        return self._generation

    async def flush(self, *, timeout: int = 2) -> None:
        """Flush pending NATS publishes to the server.

        Ensures all buffered messages are sent before returning.
        Critical for shutdown paths where the process may exit
        immediately after.
        """
        if self._nc is not None and not self._nc.is_closed:
            await self._nc.flush(timeout=timeout)

    async def get_nc(self) -> NatsClient:
        """Return the raw NATS client, connecting if necessary.

        Used by talk tools for core pub/sub subscriptions that
        don't go through JetStream. Raises ``ConnectionError`` if
        :meth:`close` has already been called — a terminally-closed relay
        never dials again, via :meth:`_ensure_connected`'s own check.
        """
        await self._ensure_connected()
        if self._nc is None:  # pragma: no cover — _ensure_connected guarantees this
            msg = "NATS client not available after connect"
            raise RuntimeError(msg)
        return self._nc

    async def _live_nc_or_reconnect(self) -> NatsClient:
        """Return ``self._nc`` if live, else reconnect via :meth:`get_nc`.

        Best-effort notification publishes (:meth:`_publish_talk_notification`,
        :meth:`_publish_inbox_notification`) need only the raw core-NATS
        client, not JetStream/KV provisioning — but after a client rebuild
        (``_force_reconnect``/``_on_closed`` clear ``self._nc``), reading
        ``self._nc`` directly and bailing on ``None`` silently no-ops
        instead of reconnecting.  Checking the cached client
        first and only calling :meth:`get_nc` (``_ensure_connected``
        underneath) when it is actually gone or closed avoids forcing a
        full reconnect/re-provisioning cycle on every publish when the
        client is already live — the common case.

        ``self._nc is None or self._nc.is_closed`` is the *complete* and
        *sufficient* staleness predicate here, not an approximation: every
        path that discards the live client — ``_force_reconnect`` (wedge
        teardown), ``_on_closed`` (nats-py gives up reconnecting), and
        ``close()`` — sets ``self._nc`` to ``None`` (or
        leaves it in a state where ``is_closed`` is ``True``) as part of
        that same transition, unconditionally.  There is no reachable state
        in which the live connection has been superseded or torn down but
        ``self._nc`` still holds a non-``None``, non-closed reference to
        it — nats-py's own in-place keepalive reconnect (``reconnected_cb``)
        never replaces the client object at all, only ``connection_generation``-
        bumping events do, and every one of those clears this exact pair of
        conditions.  So a cached client that is neither ``None`` nor closed
        is, by construction, the live one: there is nothing narrower to
        check, and nothing broader (like requiring ``_js``/``_kv`` to also
        be provisioned, which :meth:`get_nc`'s underlying
        ``_ensure_connected`` does) is *necessary* for a bare core-NATS
        publish, which never touches JetStream or KV at all.

        Two additional guards close gaps a bare staleness check leaves
        open. First, ``self._closed`` — set only by :meth:`close` —
        short-circuits before touching the network
        at all: a wake poke that fires after the session has explicitly
        closed must not resurrect a connection nothing will ever close
        again. Second, the fall-through to :meth:`get_nc` is wrapped in
        :func:`asyncio.timeout`: unguarded, it can dial and fully
        re-provision (bounded only by ``_CONNECT_PROVISION_TIMEOUT`` = 20s,
        plus the dial itself) *inside* a caller that is supposed to be a
        best-effort, near-instant poke — the "never blocks" claim above is
        true only for the common case where ``nc`` is already live; the
        reconnect fall-through needs its own, tighter bound to keep it
        true when the client is down too.
        """
        self._raise_if_closed()
        nc = self._nc
        if nc is None or nc.is_closed:
            async with asyncio.timeout(_NOTIFY_RECONNECT_TIMEOUT):
                return await self.get_nc()
        return nc

    async def _ensure_names_kv(self) -> KeyValue:
        """Return the names KV handle, connecting if necessary."""
        await self._ensure_connected()
        if self._names_kv is None:  # _open_connection sets it with the other handles
            raise RelayConnectError("Relay connection has no names bucket")
        return self._names_kv
