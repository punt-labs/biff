"""The connection of a NATS relay: track it, provision on it, recover it."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable
from typing import TYPE_CHECKING

from nats.js.errors import (
    BucketNotFoundError,
    KeyNotFoundError,
    NotFoundError,
)

from biff.daemon.stores.nats_connection import NatsSupport
from biff.daemon.stores.nats_connector import NatsConnector
from biff.wire.models import RelayConnectError

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient
    from nats.js.kv import KeyValue


__all__ = ["NatsLink"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")

_NOTIFY_RECONNECT_TIMEOUT = 3.0  # bound live_nc_or_reconnect's fall-through
# dial+provision (_CONNECT_PROVISION_TIMEOUT=20s) so a best-effort wake poke
# stays best-effort — deliver() already published durably by the time this
# runs, so the poke must never sit and wait on a cold reconnect.

# Proactive wedge detection.  A half-open connection (socket up,
# server unresponsive) makes every JS/KV request raise ``nats: timeout``.
# The keepalive path (DES-041) recovers in ~60-80s; the proactive detector
# beats it by tearing the connection down after this many *consecutive*
# runtime timeouts on a still-connected socket, so the next
# ``ensure_connected`` dials a fresh client.  Each timed-out request blocks
# for the nats-py JetStream request timeout (5s), so the detection bound is
# ``_WEDGE_FORCE_RECONNECT_THRESHOLD * 5s`` = ~15s — 4-5x faster than
# keepalive.  Three consecutive failures (not one) are required: a single slow
# request is one timeout that a following success clears, and three independent
# failed round-trips (~15s of sustained unresponsiveness) cannot be a transient
# blip.  This mirrors the keepalive's own "3 missed PINGs" wedge criterion.
_WEDGE_FORCE_RECONNECT_THRESHOLD = 3


class NatsLink(NatsConnector):
    """The one NATS connection of a relay, and the recovery of it when it wedges.

    The relay owns one link and its mixins reach the connection through it:
    :meth:`ensure_connected` for the JetStream and KV handles, :meth:`tracked`
    for a request that feeds the connection-health diagnostics, and
    :meth:`get_nc` for the raw client.
    """

    @property
    def client(self) -> NatsClient | None:
        """The live client, or ``None`` when none is dialed or it was discarded."""
        return self._nc

    @property
    def generation(self) -> int:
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

    async def close(self) -> None:
        """Close the NATS connection — permanently.

        Sets the terminal ``_closed`` flag :meth:`live_nc_or_reconnect`
        and :meth:`ensure_connected` check: nothing redials after this
        call, unlike a wedge teardown.

        Holds ``_connect_lock`` for the same reason :meth:`ensure_connected`
        does: a reconnect racing this call must not install a client after
        ``close()`` has already run, and the *only* way to guarantee that
        ordering is for the two to serialize on the same lock.  Whichever
        acquires it first completes fully (a reconnect already in flight
        finishes and is then torn down cleanly by ``close()`` right here; a
        reconnect that arrives after sees ``_closed`` set inside the lock and
        never dials at all).
        """
        async with self._connect_lock:
            self._closed = True
            if self._nc is not None:
                await NatsSupport.close(self._nc)
                self._nc = self._js = self._kv = self._names_kv = None

    async def tracked[T](self, operation: str, awaitable: Awaitable[T]) -> T:
        """Await a runtime JS/KV request, feeding connection-health diagnostics.

        On ``nats: timeout`` the wedge onset is recorded once (with transport
        state) before re-raising, so callers see identical behavior.  On
        success any active wedge is cleared with a single recovery line.
        This is the choke point every hot-loop relay method routes its
        primary request through, so onset/recovery is logged once — never
        once per ArrivalPoll pass.

        Health accounting is charged to the client that *owned* the request,
        captured before the await.  If keepalive declares that client down and
        ``ensure_connected`` dials a fresh one while the request is pending,
        ``self._nc`` no longer matches ``owner`` when the request settles.  A
        timeout or success on a superseded client is then a no-op for the live
        connection — it must never force-reconnect a healthy client nor clear
        the live client's wedge latch (Copilot: tracked-timeout race).
        """
        # INVARIANT: callers fetch the handle via ``ensure_connected()``
        # immediately before each ``tracked``, with no ``await`` in between —
        # so ``owner = self._nc`` at entry is the connection the awaitable runs
        # on.  ``owner`` is the attribution token for the request; an ``await``
        # in that gap could let a concurrent rebuild swap ``self._nc`` while the
        # awaitable still runs on the stale handle, so a timeout on that handle
        # would be misattributed to the fresh client and could spuriously
        # force-reconnect it.  Sites issuing two sequential ``tracked`` calls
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

        Fired by :meth:`tracked` after ``_WEDGE_FORCE_RECONNECT_THRESHOLD``
        consecutive runtime timeouts on a still-connected socket — the
        half-open signature (DES-041).  Rather than wait out the
        ~60-80s keepalive floor, close the socket and clear the cached handles;
        the next :meth:`ensure_connected` dials a fresh client.

        Serialised on ``_connect_lock`` against concurrent rebuilds
        (``ensure_connected`` / ``_open_connection`` / ``close``
        all hold it — a race with any of them is now
        prevented by the lock itself, not merely handled after the fact
        by idempotence).  ``tracked`` requests never run under that
        lock, so acquiring it here cannot deadlock.  The wedged client is
        still captured before the lock and re-checked under it, since a
        rebuild or close can still have replaced or cleared
        ``self._nc`` while this call waited its turn for the lock — a
        mismatch there is a no-op — it never tears down a freshly built
        connection.  The re-check also skips a client that
        stopped being connected while we waited for the lock: if nats-py's own
        keepalive flipped it to reconnecting after the ``tracked`` gate saw it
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
        never dials again, via :meth:`ensure_connected`'s own check.
        """
        await self.ensure_connected()
        if self._nc is None:  # pragma: no cover — ensure_connected guarantees this
            msg = "NATS client not available after connect"
            raise RuntimeError(msg)
        return self._nc

    async def live_nc_or_reconnect(self) -> NatsClient:
        """Return the live client, else reconnect via :meth:`get_nc`.

        Best-effort notification publishes need only the raw core-NATS
        client, not JetStream/KV provisioning — but after a client rebuild
        (``_force_reconnect``/``_on_closed`` clear ``self._nc``), reading
        ``self._nc`` directly and bailing on ``None`` silently no-ops
        instead of reconnecting.  Checking the cached client
        first and only calling :meth:`get_nc` when it is actually gone or
        closed avoids forcing a full reconnect/re-provisioning cycle on every
        publish when the client is already live — the common case.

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
        never replaces the client object at all, only ``generation``-
        bumping events do, and every one of those clears this exact pair of
        conditions.  So a cached client that is neither ``None`` nor closed
        is, by construction, the live one.

        Two additional guards close gaps a bare staleness check leaves
        open. First, ``self._closed`` — set only by :meth:`close` —
        short-circuits before touching the network
        at all: a wake poke that fires after the session has explicitly
        closed must not resurrect a connection nothing will ever close
        again. Second, the fall-through to :meth:`get_nc` is wrapped in
        :func:`asyncio.timeout`: unguarded, it can dial and fully
        re-provision (bounded only by ``_CONNECT_PROVISION_TIMEOUT`` = 20s,
        plus the dial itself) *inside* a caller that is supposed to be a
        best-effort, near-instant poke, so the reconnect fall-through needs
        its own, tighter bound.
        """
        if self._closed:
            raise self._closed_error()
        nc = self._nc
        if nc is None or nc.is_closed:
            async with asyncio.timeout(_NOTIFY_RECONNECT_TIMEOUT):
                return await self.get_nc()
        return nc

    async def ensure_names_kv(self) -> KeyValue:
        """Return the names KV handle, connecting if necessary."""
        await self.ensure_connected()
        if self._names_kv is None:  # _open_connection sets it with the other handles
            raise RelayConnectError("Relay connection has no names bucket")
        return self._names_kv
