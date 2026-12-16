"""The health of a NATS connection: its lifetime, recoveries and wedge signal."""

from __future__ import annotations

import logging
import time
from typing import Self, final

from biff.wire.scrub import Scrub

__all__ = ["ConnectionHealth"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")


@final
class ConnectionHealth:
    """Single source of connection-health diagnostics for a NATS relay.

    Tracks connection lifetime, recovery latency, and the consecutive
    runtime-timeout count that signals a half-open connection (socket up,
    server unresponsive).  Every connection-cluster log line is emitted
    here so onset and recovery are logged once, not once per ArrivalPoll pass
    (DES logging standard: log at the decision point, not every layer).

    Timings use ``time.monotonic()`` — immune to wall-clock adjustments.
    The consecutive-timeout count is exposed via :attr:`consecutive_timeouts`,
    and :meth:`should_force_reconnect` latches the once-per-episode decision to
    force a proactive reconnect.  This class only *decides*; it never
    changes connection state — the relay owns the teardown.
    """

    __slots__ = (
        "_connected_at",
        "_disconnected_at",
        "_force_reconnect_fired",
        "_host",
        "_last_ok",
        "_timeout_count",
        "_total_attempts",
        "_total_timeouts",
        "_wedge_onset_at",
    )

    _host: str
    _connected_at: float | None
    _disconnected_at: float | None
    _last_ok: float | None
    _timeout_count: int
    _wedge_onset_at: float | None
    _force_reconnect_fired: bool
    # Cumulative, session-lifetime counters -- unlike ``_timeout_count`` (which
    # resets on every success, since it only exists to gate wedge detection)
    # these never reset.  A silent client-side retry makes a timeout
    # unobservable to a caller; these are the server-side record that lets an
    # operator measure the real rate instead of relying on which timeouts
    # happened to be noticed.
    _total_attempts: int
    _total_timeouts: int

    def __new__(cls, url: str) -> Self:
        """Create the health of a connection to *url*, with nothing recorded yet."""
        self = super().__new__(cls)
        self._host = Scrub.relay_url(url)
        self._connected_at = None
        self._disconnected_at = None
        self._last_ok = None
        self._timeout_count = 0
        self._wedge_onset_at = None
        self._force_reconnect_fired = False
        self._total_attempts = 0
        self._total_timeouts = 0
        return self

    @property
    def consecutive_timeouts(self) -> int:
        """Runtime JS/KV timeouts since the last success."""
        return self._timeout_count

    @property
    def total_attempts(self) -> int:
        """Cumulative tracked-request attempts since server start. Never resets."""
        return self._total_attempts

    @property
    def total_timeouts(self) -> int:
        """Cumulative tracked-request timeouts since server start. Never resets."""
        return self._total_timeouts

    def record_attempt(self) -> None:
        """Record one tracked-request attempt, before its outcome is known."""
        self._total_attempts += 1

    def record_connected(self, provision_ms: float, *, is_new_connection: bool) -> None:
        """Record a successful connect + provision.

        Logs INFO only for a freshly dialed connection.  A re-provision on
        an already-reconnected client updates timing state silently — the
        reconnect INFO from :meth:`record_reconnected` already covered it.
        """
        now = time.monotonic()
        self._connected_at = now
        self._last_ok = now
        self._disconnected_at = None
        self._timeout_count = 0
        self._wedge_onset_at = None
        self._force_reconnect_fired = False
        if is_new_connection:
            logger.info(
                "Connected to NATS at %s (JS/KV provisioned in %.0fms)",
                self._host,
                provision_ms,
            )

    def record_provision_timeout(self, seconds: float) -> None:
        """Log an INFO when JetStream/KV provisioning exceeds its bound.

        INFO, not WARNING: provisioning timeout tears the connection down and
        the next call reconnects — a transient, self-recovering event.  At
        WARNING it would clear the CLI's stderr floor and print into the
        interactive REPL; at INFO it reaches biff.log only.
        """
        logger.info(
            "NATS provisioning timed out after %.0fs at %s — tearing down connection",
            seconds,
            self._host,
        )

    def record_disconnected(self) -> None:
        """Log an INFO with connection lifetime — the frequency signal.

        Short lifetimes recurring in the log mean the connection keeps
        flapping; a long lifetime before a disconnect is a one-off outage.

        INFO, not WARNING: a disconnect is a transient, auto-recovering event
        (nats-py reconnects) — it must stay off the CLI's WARNING stderr floor
        and reach biff.log only, or it prints into the interactive REPL.

        Clears the wedge counter and force-reconnect latch: once nats-py's
        keepalive has declared the socket down, it owns recovery, so the
        proactive teardown must not also fire.
        """
        self._timeout_count = 0
        self._wedge_onset_at = None
        self._force_reconnect_fired = False
        self._disconnected_at = time.monotonic()
        if self._connected_at is not None:
            uptime = self._disconnected_at - self._connected_at
            logger.info(
                "Disconnected from NATS at %s after %.0fs connected",
                self._host,
                uptime,
            )
        else:
            logger.info("Disconnected from NATS at %s", self._host)
        self._connected_at = None

    def record_reconnected(self) -> None:
        """Log an INFO with downtime since disconnect — the recovery latency.

        Resets the wedge counter: the reconnect is itself the recovery
        signal, so a later first-success must not also log a recovery line.
        """
        now = time.monotonic()
        if self._disconnected_at is not None:
            downtime = now - self._disconnected_at
            logger.info(
                "Reconnected to NATS at %s after %.0fs down", self._host, downtime
            )
        else:
            logger.info("Reconnected to NATS at %s", self._host)
        self._connected_at = now
        self._last_ok = now
        self._timeout_count = 0
        self._wedge_onset_at = None
        self._force_reconnect_fired = False

    def record_closed(self) -> None:
        """Log an INFO when the connection closes for good.

        INFO, not WARNING: a close fires on intentional teardown (CLI exit,
        disconnect) and on nats-py giving up mid-reconnect — background
        lifecycle events that must not clear the CLI's WARNING stderr floor and
        print into the interactive REPL; biff.log keeps them.

        Clears the wedge counter and force-reconnect latch: a close is a
        lifecycle reset point like connect/disconnect/reconnect, so the latch
        must not outlive it regardless of handle state (defense-in-depth —
        the next connect resets too, but the latch's safety should not depend
        on a different callback nulling the handles).
        """
        logger.info("NATS connection closed at %s", self._host)
        self._connected_at = None
        self._timeout_count = 0
        self._wedge_onset_at = None
        self._force_reconnect_fired = False

    def record_success(self) -> None:
        """Record a successful runtime JS/KV request.

        Logs a single recovery INFO when the connection had been timing
        out (a half-open period that cleared before nats-py's ping loop
        tripped a full reconnect).
        """
        now = time.monotonic()
        if self._timeout_count > 0:
            onset = self._wedge_onset_at
            over = now - onset if onset is not None else 0.0
            logger.info(
                "NATS recovered after %d timeouts over %.0fs",
                self._timeout_count,
                over,
            )
            self._timeout_count = 0
            self._wedge_onset_at = None
        self._force_reconnect_fired = False
        self._last_ok = now

    def should_force_reconnect(self, threshold: int) -> bool:
        """Return ``True`` exactly once when timeouts reach *threshold*.

        The latch fires the proactive teardown once per wedge episode, not on
        every timeout past the threshold.  It is cleared whenever the counter
        resets (success, connect, reconnect, disconnect, close), so a later
        episode re-arms it.
        """
        if self._force_reconnect_fired or self._timeout_count < threshold:
            return False
        self._force_reconnect_fired = True
        return True

    def record_timeout(self, operation: str, *, is_connected: bool) -> None:
        """Record a runtime JS/KV timeout, logging the onset once at INFO.

        The first timeout after a healthy period is the wedge onset — it
        describes the connection state and staleness in prose so the log is
        self-explaining.  Repeats are counted silently to avoid loop-spam.

        INFO, not WARNING: a half-open timeout self-recovers (keepalive or the
        proactive teardown reconnects), so it must stay off the CLI's WARNING
        stderr floor and reach biff.log only — otherwise the onset prints into
        the interactive REPL.

        The wording tracks the actual state: a still-connected socket that
        stops answering is half-open; a socket that is mid-reconnect is
        described as such, so the line never overstates the diagnosis.

        Only for wedge-gating purposes — bumps :attr:`consecutive_timeouts`,
        which the force-reconnect gate reads.  Callers on a superseded
        client (owner mismatch in ``NatsLink.tracked``) must not reach this method,
        since it is not their wedge episode to attribute — but the timeout
        is still real and must still reach :meth:`record_timeout_attempt`,
        which every caller reaches unconditionally.
        """
        if self._timeout_count == 0:
            self._wedge_onset_at = time.monotonic()
            if is_connected:
                state = (
                    "connection appears half-open — socket still open but the "
                    "server is not responding"
                )
            else:
                state = "connection is not responding — socket is reconnecting"
            logger.info(
                "NATS request timed out (%s); %s, last successful request %s ago",
                operation,
                state,
                self._seconds_since(self._last_ok),
            )
        self._timeout_count += 1

    def record_timeout_attempt(self) -> None:
        """Bump the cumulative timeout counter. Called for every real timeout.

        Unlike :meth:`record_timeout`, this is unconditional — a timeout on
        a superseded client (owner mismatch in ``NatsLink.tracked``) still re-raises
        to the caller as a real timeout, and must still count toward the
        measurable rate, even though it isn't this connection's
        wedge episode to attribute for gating purposes.
        """
        self._total_timeouts += 1

    @staticmethod
    def _seconds_since(last_ok: float | None) -> str:
        """Return a human phrase for staleness since the last good request."""
        if last_ok is None:
            return "an unknown time"
        return f"{time.monotonic() - last_ok:.0f}s"
