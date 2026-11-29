"""FastMCP application factory.

``create_server`` builds a fully configured FastMCP instance with all
tools registered. The returned server is run via ``mcp.run(transport=...)``.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import time
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from datetime import UTC, datetime
from traceback import extract_tb
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from mcp.shared.exceptions import MCPError
from mcp.types import INTERNAL_ERROR

from biff._stdlib import remove_active_session, sentinel_dir
from biff.models import RelayConnectError, SessionEvent, UserSession

if TYPE_CHECKING:
    from pathlib import Path

    from fastmcp import FastMCP
    from fastmcp.server.middleware import CallNext, MiddlewareContext
    from mcp.types import InitializeRequest, InitializeResult

from biff.caller_identity import CallerIdentity
from biff.nats_relay import RESERVED_KV_NAMESPACES, NatsRelay
from biff.relay import PRESENCE_LIVENESS_SECONDS, LocalRelay
from biff.server.caller_middleware import CheckoutMiddleware
from biff.server.caller_policy import CallerPolicy
from biff.server.channel_server import ChannelServer
from biff.server.daemon_calls import BiffdRefusedError
from biff.server.poller_supervisor import (
    PollerSupervisor,
    SentinelReaper,
)
from biff.server.relay_lifecycle import RelayLifecycle
from biff.server.state import ServerState
from biff.server.tools import _descriptions, register_all_tools, register_channel_tools
from biff.tty import build_session_key

logger = logging.getLogger(__name__)


async def _finish_cleanup(cleanup: Coroutine[object, object, None]) -> None:
    """Delay caller cancellation until teardown has finished under ownership.

    Shield a separate task, not merely one await: repeated cancellation of
    the lifespan must never leave that task running after its lock is released.
    Preserve the first cancellation, including its message, after joining.
    """
    task = asyncio.create_task(cleanup)
    joined = asyncio.gather(task, return_exceptions=True)
    original = sys.exception()
    cancellation = original if isinstance(original, asyncio.CancelledError) else None
    while not joined.done():
        try:
            await asyncio.shield(joined)
        except asyncio.CancelledError as exc:
            if cancellation is None:
                cancellation = exc
    if cancellation is not None:
        # Retrieve any teardown failure without replacing the caller's cancel.
        try:
            task.result()
        except BaseException:
            logger.warning("Cleanup failed during cancellation", exc_info=True)
        raise cancellation
    if original is not None:
        # Teardown must not replace an exception from the lifespan body/startup.
        result = joined.result()[0]
        if isinstance(result, BaseException):
            logger.warning("Cleanup failed while unwinding: %s", result)
        return
    task.result()


async def _run_cleanup_steps(
    steps: Sequence[Callable[[], Awaitable[None]]],
) -> None:
    """Attempt every teardown stage, then propagate its first failure."""
    failure: BaseException | None = None
    for step in steps:
        try:
            await step()
        except (Exception, asyncio.CancelledError) as exc:
            logger.warning("Teardown stage failed", exc_info=True)
            if failure is None:
                failure = exc
    if failure is not None:
        raise failure


async def _cleanup_action(action: Callable[[], None]) -> None:
    """Adapt a synchronous teardown stage without moving it off-thread."""
    action()


def _remove_active_markers(state: ServerState) -> None:
    """Best-effort active-marker cleanup for this session."""
    with suppress(OSError):
        remove_active_session(state.session_key)


# Org-repo discovery is non-critical (stale data is acceptable, per
# ``_refresh_org_repos``'s own docstring) but was running every 60s heartbeat
# tick on the same shared connection as user-facing calls like
# ``read_messages``, accounting for 70% of captured runtime timeouts and
# tripping the wedge-detection reconnect threshold on their behalf.
# Throttling this call to a slower cadence shrinks its share of
# that shared budget without touching the wedge-detection machinery itself.
_ORG_REPOS_REFRESH_INTERVAL = 600.0  # seconds

# Bound each best-effort NATS teardown call independently of nats-py's own
# per-request timeout.  nats-py reconnects forever on a lost connection
# (``_MAX_RECONNECT_ATTEMPTS = -1`` in nats_relay.py, DES-019 — correct for
# a long-lived server, since a network blip must never kill the session),
# so a request issued while nats-py is mid-reconnect can ride that policy
# and block far past its nominal request timeout.  Shutdown code has
# already decided the session is ending regardless of server
# acknowledgment — every step below already treats failure as
# "log and move on," so bounding each step to a few seconds turns a
# wedged connection into a slow-but-finite teardown instead of the tier
# hanging indefinitely.
_TEARDOWN_STEP_TIMEOUT = 3.0


class _SessionCaptureMiddleware(Middleware):
    """Capture the handshake-era session before the first tool call.

    Corresponds to ``CaptureSession`` in the Z model (notification.tex).
    """

    async def on_initialize(
        self,
        context: MiddlewareContext[InitializeRequest],
        call_next: CallNext[InitializeRequest, InitializeResult | None],
    ) -> InitializeResult | None:
        result = await call_next(context)
        await ChannelServer.capture_handshake_session(context.fastmcp_context)
        return result


def _write_sentinel(repo_name: str, session_key: str) -> None:
    """Create a sentinel file marking a session for removal.

    Relay-agnostic — writes to ``~/.punt-labs/biff/sentinels/{repo}/`` so that
    any running server's reaper task can process it.  Safe to call
    from signal handlers (sync I/O only).
    """
    d = sentinel_dir(repo_name)
    d.mkdir(parents=True, exist_ok=True)
    (d / session_key.replace(":", "-")).write_text(session_key)


def _remove_sentinel(repo_name: str, session_key: str) -> None:
    """Remove a sentinel once its session has genuinely been cleaned up.

    Pairs with :func:`_write_sentinel` — a sentinel written defensively
    before a best-effort teardown attempt must be cleared once
    that attempt actually succeeds, or every future reaper tick would
    redundantly re-process an already-deleted session.
    """
    (sentinel_dir(repo_name) / session_key.replace(":", "-")).unlink(missing_ok=True)


# (action, exception types it may raise, fixed stderr label for a failure)
_SignalCleanupStep = tuple[Callable[[], None], tuple[type[Exception], ...], bytes]

_UNEXPECTED_CLEANUP_ERROR = b"biff: signal cleanup: unexpected error\n"


def _report_cleanup_failure(label: bytes) -> None:
    """Write *label* to fd 2, swallowing a failed write itself.

    Called only from inside ``_run_signal_cleanup_steps``.  fd 2 can be
    closed or redirected to a broken pipe by the time the signal handler
    runs; if ``os.write`` itself raised uncaught here, that exception
    would escape the cleanup loop and skip the terminating ``os.kill``
    that follows it in ``_signal_handler`` -- reintroducing the exact
    orphan-process hang this handler exists to prevent, on the failure
    path.  ``OSError`` is the specific, narrow exception ``os.write``
    raises for a bad fd (PY-EH-6: this single ``write()`` call is a true
    system boundary).
    """
    with suppress(OSError):
        os.write(2, label)


def _run_signal_cleanup_steps(steps: Sequence[_SignalCleanupStep]) -> None:
    """Run best-effort signal-handler cleanup steps, reporting failures.

    Called only from inside ``_signal_handler``.  A failed step reports
    via ``os.write(2, label)`` with a pre-built, fixed-form bytes literal
    -- never logging, never string formatting at call time.  A Python
    signal handler is deferred to run on the main thread at the next
    bytecode boundary; if that boundary lands while the main thread (or a
    thread it must wait on) already holds the logging module's lock,
    calling ``logger.warning()`` from here could block forever --
    reintroducing the exact hang this handler exists to prevent.  Writing
    a compiled bytes constant straight to fd 2 touches no lock and needs
    no formatting, so it cannot deadlock the way logging can.
    """
    for step, errors, label in steps:
        try:
            step()
        except errors:
            _report_cleanup_failure(label)
        except BaseException:  # noqa: BLE001 -- see below (PY-EH-6)
            # A step can only be trusted to raise the types it declared
            # *today*.  If a future step's callee starts raising something
            # outside its declared tuple, the exception must not be allowed
            # to escape this loop and skip the terminating os.kill below --
            # that would silently reintroduce the exact hang this handler
            # exists to prevent.  Not hypothetical: the sentinel step below
            # calls Path.home() on every invocation (via sentinel_dir() ->
            # biff_data_dir()), which raises RuntimeError, not OSError,
            # when HOME is unset and pwd.getpwuid() can't resolve the
            # user -- caught here even after that step's own tuple is
            # widened, because the next step someone adds may get its
            # tuple wrong too.  A signal handler whose only remaining job
            # is to reach that os.kill is the clearest system boundary in
            # this codebase, which is what PY-EH-6 requires for a catch
            # this broad.  BaseException (not Exception) is deliberate:
            # KeyboardInterrupt or a second signal arriving mid-cleanup is
            # exactly the case where the exit path must not be lost.
            _report_cleanup_failure(_UNEXPECTED_CLEANUP_ERROR)


async def _refresh_org_repos(state: ServerState) -> None:
    """Re-discover org repos and update state if changed.

    Non-critical — a stale ``org_repos`` is acceptable, so errors
    are logged at DEBUG and swallowed. Throttled to
    ``_ORG_REPOS_REFRESH_INTERVAL`` (independent of the heartbeat tick
    interval) so this call stops dominating the shared connection's
    timeout budget — the throttle timestamp is recorded before
    the attempt, on both success and failure, so a failing relay cannot
    turn this into a hot retry loop every tick.
    """
    if not state.config.orgs or not isinstance(state.relay, NatsRelay):
        return
    now = time.monotonic()
    refreshed_at = state.org_repos_refreshed_at
    if refreshed_at is not None and now - refreshed_at < _ORG_REPOS_REFRESH_INTERVAL:
        return
    object.__setattr__(state, "org_repos_refreshed_at", now)
    try:
        new_org_repos = await state.relay.discover_repos_for_orgs(state.config.orgs)
        # An empty result is transient: keep the stale data.
        if new_org_repos and new_org_repos != state.org_repos:
            object.__setattr__(state, "org_repos", new_org_repos)
            logger.info("Org repos refreshed: %s", sorted(new_org_repos))
    except Exception:
        logger.debug("Org discovery refresh failed", exc_info=True)


async def _heartbeat_loop(
    state: ServerState, shutdown: asyncio.Event, *, interval: float = 60.0
) -> None:
    """Periodic heartbeat to keep this session alive in the relay.

    ``heartbeat()`` updates ``last_active`` and resets a NATS key's TTL; if
    the process sleeps or dies the heartbeats stop and the relay expires the
    session.  It never touches ``last_tool_at`` (the idle time ``/who``
    shows): only a real tool call may advance that, and the plugin hook's
    stamp of one is carried over by ``ServerState.heartbeat``.
    """
    # NATS logs a wedge's onset and recovery itself (_ConnectionHealth), so its
    # ticks stay at DEBUG; any other relay warns on the first failure and on
    # recovery (levels[0]), and drops to DEBUG while it keeps failing.
    first = logging.DEBUG if isinstance(state.relay, NatsRelay) else logging.WARNING
    levels = (first, logging.DEBUG)
    failing = False
    while not shutdown.is_set():
        with suppress(TimeoutError):
            await asyncio.wait_for(shutdown.wait(), timeout=interval)
            return  # Shutdown requested
        try:
            await state.heartbeat()
        except Exception:
            logger.log(levels[failing], "Heartbeat failed", exc_info=True)
            failing = True
        else:
            if failing:
                logger.log(levels[0], "Heartbeat recovered")
            failing = False
        await _refresh_org_repos(state)


def _kv_key_to_session_key(kv_key: str, repo_name: str) -> str | None:
    """Convert a KV key (``{repo}.{user}.{tty}``) to a session key (``user:tty``).

    Returns ``None`` if the key format is unexpected, belongs to a
    different repo, or is a non-session key (wall, encryption keys).
    Structural filtering per DES-016.
    """
    parts = kv_key.split(".", maxsplit=2)
    if len(parts) != 3:
        return None
    if parts[0] != repo_name:
        return None
    # Skip reserved KV namespaces (encryption keys — DES-016).
    if parts[1] in RESERVED_KV_NAMESPACES:
        return None
    return f"{parts[1]}:{parts[2]}"


async def _run_kv_watch(
    relay: NatsRelay,
    state: ServerState,
    shutdown: asyncio.Event,
    cache: dict[str, UserSession],
) -> None:
    """Run a single KV watch cycle until shutdown.

    Keep the NATS connection alive during napping so wall changes and session events
    are detected in real-time regardless of activity state.

    The watch is the ``kvWatch`` kind of ``SubKind`` in ``nats-relay.tex``
    and obeys its ``Subscribe`` transition: the generation it is bound to
    is recorded at ``watchall()``, and when the relay dials a new client
    past it the cycle ends so the supervisor re-subscribes.  A client
    replacement silently orphans the subscription, and an orphaned
    watcher's ``updates()`` times out exactly like an idle bucket, so the
    generation comparison is the only way to tell them apart.  An in-place
    nats-py reconnect keeps the generation and replays the subscription,
    so it is left alone.
    """
    kv = await relay.get_kv()
    # Recorded before ``watchall()``: a dial racing the subscribe is seen as
    # an advance and costs one spurious restart, never a missed one.
    bound_generation = relay.connection_generation
    watcher = await kv.watchall()  # pyright: ignore[reportUnknownMemberType]
    try:
        # Use watcher.updates() instead of ``async for`` because nats.py's
        # __anext__ raises StopAsyncIteration on the snapshot-done None
        # marker, terminating the iterator and creating a blind window
        # where notifications can be missed before the restart loop
        # re-creates the watcher.
        while not shutdown.is_set():
            if relay.connection_generation > bound_generation:
                logger.info("KV watcher superseded by a new client; rebinding")
                return
            try:
                entry = await watcher.updates(timeout=5.0)  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
            except TimeoutError:
                continue  # No updates within timeout window
            if entry is None:
                continue  # Snapshot-done marker
            key = str(entry.key)  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportAttributeAccessIssue]
            if key == NatsRelay.wall_kv_key(state.config.repo_name):
                # Wake the poller so it detects the wall change.  Do NOT
                # call refresh_wall here — sending MCP notifications from a
                # background task is unreliable.  The poller handles
                # notification delivery from its own coroutine context.
                state.wake.wake()
                continue
            await _handle_kv_entry(entry, relay, state, cache)
    finally:
        # Tear the watcher down best-effort. On the generation-advance rebind
        # path the superseding dial has already closed the old client, so the
        # UNSUB that watcher.stop() sends raises ConnectionClosedError — an
        # expected failure, suppressed exactly as _reconcile_always_on_sub
        # suppresses the orphaned-handle unsubscribe. The close is also bounded
        # like safe_close: on a half-open socket the underlying wait can stall,
        # and this runs where a hang would freeze the supervisor. Letting either
        # the expected close error or a timeout escape would replace the
        # intentional return with an exception, sending every healthy rebind
        # through the supervisor's error branch (a 2s blind window). The watcher
        # is being discarded, so abandoning the stop is safe.
        try:
            async with asyncio.timeout(_TEARDOWN_STEP_TIMEOUT):
                await watcher.stop()  # type: ignore[no-untyped-call]  # pyright: ignore[reportUnknownMemberType]
        except TimeoutError:
            logger.warning(
                "KV watcher stop did not finish within %.1fs — abandoning it",
                _TEARDOWN_STEP_TIMEOUT,
            )
        except Exception:  # noqa: BLE001
            # Expected on the rebind path: UNSUB on an already-closed client.
            logger.debug("KV watcher stop failed (client already closed)")


async def _kv_watcher_loop(
    state: ServerState,
    shutdown: asyncio.Event,
) -> None:
    """Watch KV changes for wall updates and session events (wtmp).

    Handles:
    - **Wall changes**: detected in ``_run_kv_watch()`` when the KV key
      matches ``NatsRelay.wall_kv_key(state.config.repo_name)``.  Wakes
      the poller, which detects the change and fires the MCP
      notification from its own coroutine context.
    - **Session logout events**: for *other* sessions that disappear
      via TTL expiry or crash (no graceful shutdown).  Our own session's
      logout is written explicitly by ``_append_logout_event()`` during
      graceful shutdown.

    **Duplicate risk**: If multiple servers are running, each may
    observe the same KV delete and write a logout event.  This is
    acceptable — ``/last`` pairs events by session_key, so extra
    logouts are harmless (they won't match a login).
    """
    relay = state.relay
    if not isinstance(relay, NatsRelay):
        return  # LocalRelay does not support KV watches

    cache: dict[str, UserSession] = {}

    while not shutdown.is_set():
        try:
            await _run_kv_watch(relay, state, shutdown, cache)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.debug("KV watcher restarting after error", exc_info=True)
            with suppress(TimeoutError):
                await asyncio.wait_for(shutdown.wait(), timeout=2.0)


async def _handle_kv_entry(
    entry: object,  # nats KeyValue.Entry (untyped)
    relay: NatsRelay,
    state: ServerState,
    cache: dict[str, UserSession],
) -> None:
    """Route a single KV watch entry to the appropriate handler."""
    key = str(entry.key)  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType,reportUnknownArgumentType,reportAttributeAccessIssue]
    session_key = _kv_key_to_session_key(key, state.config.repo_name)
    if session_key is None:
        return

    op = entry.operation  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType,reportAttributeAccessIssue]
    val = entry.value  # type: ignore[attr-defined]  # pyright: ignore[reportUnknownMemberType,reportAttributeAccessIssue]
    if op is None and val is not None:
        # PUT — cache the session data
        try:
            session = UserSession.model_validate_json(
                val  # pyright: ignore[reportUnknownArgumentType]
            )
            cache[session_key] = session
        except Exception:  # noqa: BLE001
            logger.debug("Failed to parse session KV entry")
    elif op in ("DEL", "PURGE"):
        await _handle_kv_delete(relay, state, cache, session_key)


async def _handle_kv_delete(
    relay: NatsRelay,
    state: ServerState,
    cache: dict[str, UserSession],
    session_key: str,
) -> None:
    """Handle a KV delete event — append logout for crashed/expired sessions.

    Skips our own session key because graceful shutdown writes the
    logout event explicitly in ``_append_logout_event()`` before the
    watcher is stopped.  For *other* sessions (TTL expiry, crash),
    any running server can write the logout on their behalf.
    """
    if session_key == state.session_key:
        return  # Our own shutdown writes logout explicitly
    cached = cache.pop(session_key, None)
    if cached is None:
        logger.debug("No cached session on DEL, skipping wtmp")
        return
    try:
        await relay.append_wtmp(SentinelReaper.logout_event(session_key, cached))
    except Exception:
        logger.warning("Failed to append wtmp logout", exc_info=True)


async def _shutdown_tasks(
    shutdown: asyncio.Event, tasks: list[asyncio.Task[None]], *, timeout: float = 5.0
) -> None:
    """Stop background tasks cooperatively, falling back to hard cancel.

    Sets the *shutdown* event so tasks exit cleanly between iterations
    (avoids cancelling mid-NATS-I/O which corrupts shared connections).
    Waits up to *timeout* seconds for all tasks to finish, then
    force-cancels any stragglers.  Suppresses ``CancelledError`` at
    every ``await`` because this runs inside a ``finally`` block that
    may itself be responding to cancellation.
    """
    shutdown.set()
    try:
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(
                asyncio.gather(*tasks, return_exceptions=True),
                timeout=timeout,
            )
    finally:
        for t in tasks:
            if not t.done():
                t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def _append_login_event(state: ServerState, tty_name: str) -> None:
    """Append a login event to wtmp for the current session."""
    session = await state.relay.get_session(state.session_key)
    if session is None:
        return
    login_event = SessionEvent(
        session_key=state.session_key,
        event="login",
        user=state.config.user,
        tty=state.tty,
        tty_name=tty_name,
        hostname=state.hostname,
        pwd=state.pwd,
        timestamp=session.last_active,
        plan=session.plan,
        repo=state.config.repo_name,
    )
    try:
        await state.relay.append_wtmp(login_event)
    except Exception:
        logger.warning("Failed to append wtmp login event", exc_info=True)


async def _append_logout_event(state: ServerState) -> None:
    """Append a logout event to wtmp for the current session.

    Uses only local state — no NATS round-trips to fetch session data.
    This is critical because the MCP subprocess may be killed at any
    moment after Claude Code closes stdio.  After publishing, flushes
    the NATS connection to ensure the event reaches the server before
    the process exits.
    """
    logout_event = SessionEvent(
        session_key=state.session_key,
        event="logout",
        user=state.config.user,
        tty=state.tty,
        tty_name=_descriptions.get_tty_name(),
        hostname=state.hostname,
        pwd=state.pwd,
        timestamp=datetime.now(UTC),
    )
    try:
        await asyncio.wait_for(
            state.relay.append_wtmp(logout_event), timeout=_TEARDOWN_STEP_TIMEOUT
        )
    except Exception:
        logger.warning("Failed to append wtmp logout event", exc_info=True)
        return
    # Flush ensures the publish hits the wire before process exit.  Separate
    # try/except from the append above: a flush failure means the append
    # already succeeded, so logging it as an append failure would be
    # misleading (Copilot).
    if isinstance(state.relay, NatsRelay):
        try:
            await asyncio.wait_for(state.relay.flush(), timeout=_TEARDOWN_STEP_TIMEOUT)
        except Exception:
            logger.warning("Failed to flush wtmp logout event", exc_info=True)


def _find_orphaned_logins(
    events: list[SessionEvent],
    active_keys: set[str],
) -> list[SessionEvent]:
    """Return login events that have no matching logout and no active session."""
    logout_keys = {e.session_key for e in events if e.event == "logout"}
    orphans: list[SessionEvent] = []
    seen: set[str] = set()
    for event in events:
        if event.event != "login" or event.session_key in seen:
            continue
        seen.add(event.session_key)
        has_logout = event.session_key in logout_keys
        is_active = event.session_key in active_keys
        if not has_logout and not is_active:
            orphans.append(event)
    return orphans


async def _close_orphaned_logins(
    state: ServerState,
    active_sessions: list[UserSession],
) -> None:
    """Write retroactive logout events for sessions that died without cleanup.

    At startup, fetches recent wtmp events and identifies login events
    with no matching logout and no active KV session.  For each orphan,
    writes a logout event with the session's ``last_active`` timestamp
    as the logout time (last-seen heuristic).  Falls back to the login
    timestamp if the session is no longer in KV.

    This is the primary logout mechanism — MCP subprocess death prevents
    async cleanup in the ``finally`` block, so orphan detection on the
    next startup is the only reliable path.
    """
    try:
        events = await state.relay.get_wtmp(count=100)
    except Exception:  # noqa: BLE001
        return

    if not events:
        return

    # Build a map of session_key → last_active from current KV sessions.
    # Sessions whose last heartbeat is outside the liveness window (older
    # than 2 heartbeat intervals) are treated as dead — their KV entry
    # just hasn't expired yet.
    now = datetime.now(UTC)
    last_seen: dict[str, datetime] = {}
    active_keys: set[str] = {state.session_key}
    for session in active_sessions:
        key = build_session_key(session.user, session.tty)
        last_seen[key] = session.last_active
        if session.is_live(now=now, ttl_seconds=PRESENCE_LIVENESS_SECONDS):
            active_keys.add(key)
    orphaned = _find_orphaned_logins(events, active_keys)

    for login in orphaned:
        # Use the session's last heartbeat if available, otherwise
        # fall back to the login timestamp (best available data).
        logout_ts = last_seen.get(login.session_key, login.timestamp)
        logout = SessionEvent(
            session_key=login.session_key,
            event="logout",
            user=login.user,
            tty=login.tty,
            tty_name=login.tty_name,
            hostname=login.hostname,
            pwd=login.pwd,
            timestamp=logout_ts,
        )
        try:
            await state.relay.append_wtmp(logout)
        except Exception:  # noqa: BLE001
            logger.debug("Failed to close orphaned login")

    if orphaned:
        logger.info("Closed %d orphaned login(s)", len(orphaned))


async def _release_session(
    state: ServerState, *, user: str, session_key: str, tty_name: str | None
) -> None:
    """Release one session's TTY reservation and KV row.

    Removes the reap-fallback sentinel written by :func:`_lifespan_cleanup`
    before teardown started, only once ``delete_session`` actually
    succeeds.  A call that times out or raises leaves the sentinel in place,
    so a reaper — this server's own poller, another
    running server's, or the next startup's :func:`_reap_sentinels` —
    finishes the job later instead of the row silently outliving its
    process.
    """

    async def alias() -> None:
        if not tty_name:
            return
        try:
            await asyncio.wait_for(
                state.relay.release_tty_name(user, tty_name),
                timeout=_TEARDOWN_STEP_TIMEOUT,
            )
        except Exception:
            logger.warning("Failed to release TTY name %s", tty_name, exc_info=True)

    async def presence() -> None:
        await _delete_released_session(state, session_key)

    await _run_cleanup_steps([alias, presence])


async def _delete_released_session(state: ServerState, session_key: str) -> None:
    """Delete presence independently of alias-release failures."""
    try:
        await asyncio.wait_for(
            state.relay.delete_session(session_key), timeout=_TEARDOWN_STEP_TIMEOUT
        )
    except Exception:
        logger.warning("Failed to delete session", exc_info=True)
    else:
        try:
            _remove_sentinel(state.config.repo_name, session_key)
        except (OSError, RuntimeError):
            # Best-effort: the row is already gone, so a failure to remove
            # its now-stale sentinel must not abort the rest of teardown
            # (relay.close) -- the next reaper tick
            # re-processing an already-deleted session is harmless, unlike
            # skipping the steps still queued after this one.
            logger.warning("Failed to remove sentinel")


async def _release_relay(state: ServerState) -> None:
    """Release TTY names, delete sessions, and close the relay."""

    async def primary() -> None:
        await _release_session(
            state,
            user=state.config.user,
            session_key=state.session_key,
            tty_name=_descriptions.get_tty_name(),
        )

    async def close() -> None:
        await RelayLifecycle.close(state, _TEARDOWN_STEP_TIMEOUT)

    await _run_cleanup_steps([primary, close])


def _remove_unread_files(unread_path: Path | None) -> None:
    """Delete the unread-status JSON and its unread-nudge.sh sidecar.

    ``plugin/hooks/unread-nudge.sh`` tracks the last-nudged count in a
    sibling ``.nudged`` file keyed to this same path's stem. Removing only
    the JSON would let a reused PID inherit a stale sidecar whose count
    matches its first real count, silently suppressing the initial nudge.
    """
    if unread_path is None:
        return
    failure: OSError | None = None
    for path in (unread_path, *map(unread_path.with_suffix, (".nudged", ".active"))):
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            failure = failure or exc
    if failure is not None:
        raise failure


def _write_reap_fallback_sentinels(state: ServerState) -> None:
    """Write reap-fallback sentinels before the best-effort NATS teardown.

    Every teardown step is bounded (``_TEARDOWN_STEP_TIMEOUT``) and can abort
    partway through a wedged connection. Write a sentinel unconditionally so
    a timed-out delete_session cannot orphan the KV row without reaper coverage.
    The sentinel is removed by :func:`_release_session`
    only once its session's KV row is actually deleted, so a healthy
    shutdown leaves nothing behind for the reaper to redundantly process.
    """
    # (OSError, RuntimeError): matches the signal handler's tuple for the
    # same helper -- sentinel_dir() -> biff_data_dir() calls Path.home()
    # fresh on every call, which raises RuntimeError (not OSError) when
    # HOME is unset.
    try:
        _write_sentinel(state.config.repo_name, state.session_key)
    except (OSError, RuntimeError) as exc:
        # This sentinel is the only durable signal that a timed-out
        # teardown below needs reaping -- unlike the signal handler's sync
        # cleanup, this path is not itself a signal handler, so logging is
        # safe here.
        logger.warning("Failed to write reap-fallback sentinel: %s", type(exc).__name__)


async def _lifespan_cleanup(
    state: ServerState,
    shutdown: asyncio.Event,
    reaper: asyncio.Task[None],
    tasks: list[asyncio.Task[None]],
) -> None:
    """Shutdown sequence for the active lifespan.

    The reaper is stopped first and separately from the other background
    tasks, and the fallback sentinel is written immediately after: writing
    it any earlier races the still-running poller, which treats any
    sentinel matching this session's own key as a prior incarnation and
    discards it unreaped -- consuming the fallback before a
    later timed-out ``_release_relay`` ever needs it.
    ``reaper.cancel()`` interrupts an in-flight NATS call immediately
    rather than waiting on it, so this step is bounded regardless of what
    the reaper happened to be doing -- unlike routing it through the
    logout/teardown awaits below, which sit inside FastMCP's 5s disconnect
    budget and would reopen the same race from the other side.

    Logout is written next, before closing anything else -- the MCP
    subprocess may be killed at any moment after Claude Code closes
    stdio, so the logout publish must happen while the NATS connection
    is still healthy.
    """
    reaper.cancel()
    try:
        await reaper
    except asyncio.CancelledError:
        pass
    except Exception:
        # the poller can fail on its own (e.g. an unhandled error inside
        # _reap_sentinels) before this ever cancels it, in which case
        # ``await reaper`` re-raises that stored exception rather than
        # CancelledError -- letting it propagate would skip the sentinel
        # write and _release_relay below, same as _shutdown_tasks's
        # gather(..., return_exceptions=True) already protects the other
        # background tasks against.
        logger.warning("Reaper task failed during shutdown", exc_info=True)
    # Drain vox background tasks so child process waiters complete
    # before the event loop closes.  Without this, SIGCHLD fires
    # _do_waitpid on a closed loop, producing logging errors.
    from biff.integration.vox import drain_background_tasks  # noqa: PLC0415

    steps: list[Callable[[], Awaitable[None]]] = []
    if state.owns_relay:
        steps.extend(
            [
                lambda: _cleanup_action(lambda: _write_reap_fallback_sentinels(state)),
                lambda: _append_logout_event(state),
            ]
        )
    steps.extend(
        [
            lambda: _shutdown_tasks(shutdown, tasks),
            drain_background_tasks,
            lambda: _cleanup_action(lambda: _remove_unread_files(state.unread_path)),
        ]
    )
    if state.owns_relay:
        steps.append(lambda: _release_relay(state))
    steps.append(lambda: _cleanup_action(lambda: _remove_active_markers(state)))
    await _run_cleanup_steps(steps)


@asynccontextmanager
async def _active_lifespan(
    state: ServerState, live: _LiveSession
) -> AsyncGenerator[ServerState]:
    """Install signal handlers for the server's life and restore them after."""
    previous_handlers = {
        sig: signal.getsignal(sig)
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)
    }
    try:
        async with _running_lifespan(state, live) as ctx:
            yield ctx
    finally:
        # A completed lifespan must not leave a handler capable of deleting
        # the next incarnation after this one's lock is released.
        for sig, handler in previous_handlers.items():
            signal.signal(sig, handler)


async def _startup_cleanup(
    state: ServerState,
    live: _LiveSession,
    *,
    close_relay: bool = True,
) -> None:
    """Unwind resources acquired before the lifespan could yield."""
    registered_names, startup_tasks = live.registered_names, live.tasks
    for task in startup_tasks:
        task.cancel()
    await asyncio.gather(*startup_tasks, return_exceptions=True)

    async def close() -> None:
        if close_relay and state.owns_relay:
            await RelayLifecycle.close(state, _TEARDOWN_STEP_TIMEOUT)

    steps: list[Callable[[], Awaitable[None]]] = []
    if not state.served_by_biffd:  # under biffd the session's hooks own these
        steps.append(
            lambda: _cleanup_action(lambda: _remove_unread_files(state.unread_path))
        )
    if registered_names:
        steps.extend(
            [
                lambda: _cleanup_action(lambda: _write_reap_fallback_sentinels(state)),
                lambda: _release_session(
                    state,
                    user=state.config.user,
                    session_key=state.session_key,
                    tty_name=registered_names[0],
                ),
                lambda: _cleanup_action(lambda: _remove_active_markers(state)),
            ]
        )
    steps.append(close)
    await _run_cleanup_steps(steps)


async def _discover_org_repos(state: ServerState) -> None:
    """Discover repos for configured orgs (DES-034), before anything registers."""
    if state.served_by_biffd:
        return  # biffd resolves the session's relay; this process opens none
    if not (state.config.orgs and isinstance(state.relay, NatsRelay)):
        return
    org_repos = await state.relay.discover_repos_for_orgs(state.config.orgs)
    # Counts as the first refresh attempt, so the first heartbeat tick's
    # _refresh_org_repos doesn't immediately re-query on top of this one.
    object.__setattr__(state, "org_repos_refreshed_at", time.monotonic())
    # Mutate in-place so tool closures (which captured `state` during
    # registration) see the updated visible_repos.
    object.__setattr__(state, "org_repos", org_repos)
    if not org_repos:
        logger.warning("Org discovery found no repos — cross-repo visibility disabled")


@asynccontextmanager
async def _running_lifespan(
    state: ServerState,
    live: _LiveSession,
) -> AsyncGenerator[ServerState]:
    """Lifespan for an active (non-dormant) server.

    Registers signal handlers and tears down whatever the first identified
    call attached.  Nothing is registered here: no session is declared yet.
    """
    _cleaned_up = False

    def _signal_handler(signum: int, _frame: object) -> None:
        nonlocal _cleaned_up
        if _cleaned_up:
            return
        _cleaned_up = True
        # Write sentinel — relay-agnostic, picked up by any
        # running server's reaper task.  Smallest possible
        # operation (touch a file), runs first.  Steps are collected here
        # and run by ``_run_signal_cleanup_steps`` below -- see that
        # function for why a failed step reports via ``os.write(2, ...)``
        # rather than logging.
        steps: list[_SignalCleanupStep] = []
        # An unbound server has no declared session: its placeholder key
        # names nothing a reaper could clean, so it leaves no sentinel.
        if state.is_bound:
            steps.append(
                (
                    lambda: _write_sentinel(state.config.repo_name, state.session_key),
                    # RuntimeError: sentinel_dir() -> biff_data_dir() calls
                    # Path.home() fresh on every invocation, which raises
                    # RuntimeError (not OSError) when HOME is unset and
                    # pwd.getpwuid() can't resolve the user.
                    (OSError, RuntimeError),
                    b"biff: signal cleanup: sentinel write failed\n",
                )
            )
        # Signal cleanup must remove both the unread-status JSON and the
        # unread-nudge.sh sidecar even when lifespan teardown cannot run.
        steps.append(
            (
                lambda: _remove_unread_files(state.unread_path),
                (OSError,),
                b"biff: signal cleanup: unread file removal failed\n",
            )
        )
        # Best-effort sync cleanup for LocalRelay only.
        if isinstance(state.relay, LocalRelay):
            relay = state.relay
            steps.append(
                (
                    lambda: relay.write_remove_sentinel(state.session_key),
                    (OSError,),
                    b"biff: signal cleanup: remove-sentinel write failed\n",
                )
            )
            steps.append(
                (
                    lambda: relay.delete_session_sync(state.session_key),
                    (OSError, ValueError),
                    b"biff: signal cleanup: session delete failed\n",
                )
            )
        # Under biffd the row, its files and its sentinel belong to biffd's own
        # end: a sentinel written here would make a sibling's reaper delete it.
        if not state.served_by_biffd:
            _run_signal_cleanup_steps(steps)
        # signal.signal() replaces the platform's default terminate
        # disposition, so returning here leaves the process running —
        # the signal has been fully "handled" as far as the OS is
        # concerned, but nothing actually terminates it.
        #
        # sys.exit() was tried first and rejected: it raises SystemExit
        # on the main thread, which *does* unwind correctly through the
        # blocking selector call inside asyncio's event loop (verified
        # empirically with a stack-trace dump from inside the handler).
        # But the stdio transport (mcp.server.stdio.stdio_server) reads
        # stdin on a non-daemon AnyIO worker thread that stays blocked
        # in a real blocking read with no EOF pending.  CPython's normal
        # interpreter shutdown (threading._shutdown, run via atexit)
        # joins every non-daemon thread before the process actually
        # exits, so SystemExit propagating cleanly still leaves the
        # process hung forever waiting on that thread join — confirmed
        # by spawning a real subprocess, sending SIGTERM, and observing
        # it survive a 13s grace period even though the handler ran to
        # completion and the exception traceback showed a clean unwind.
        #
        # Restoring the default disposition and re-delivering the signal
        # to ourselves terminates the process at the kernel level — no
        # Python-level shutdown, no thread joins, and it yields the
        # standard 128+signum exit status.  The sentinel and best-effort
        # cleanup above already ran and are on disk before this point,
        # so nothing is lost by skipping the (broken) Python shutdown path.
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _signal_handler)

    if not state.checkout_off:
        await _discover_org_repos(state)

    logger.info("Visible repos: count=%d", len(state.visible_repos))

    try:
        yield state
    finally:
        live.shutdown.set()  # no poller restart from here on
        if live.attached and live.reaper is not None and not state.served_by_biffd:
            await _finish_cleanup(
                _lifespan_cleanup(
                    state,
                    live.shutdown,
                    live.reaper,
                    [t for t in live.tasks if t is not live.reaper],
                )
            )
        else:
            await _finish_cleanup(_startup_cleanup(state, live))


class _LiveSession:
    """The session-keyed resources attached on the first identified call.

    The lifespan owns only what is session-independent.  Registration, the
    unread file and the background tasks are keyed on the session the caller
    declares, so :meth:`attach` creates them on the first identified call and
    the lifespan tears them down if (and only if) that call happened.
    """

    def __init__(self) -> None:
        self.shutdown = asyncio.Event()
        self.registered_names: list[str] = []
        self.tasks: list[asyncio.Task[None]] = []
        self.reaper: asyncio.Task[None] | None = None
        self.attached = False
        # A session biffd holds: whether its tty name has come from biffd, and
        # the last cause biffd gave for not accepting it (said once).
        self.named = False
        self.refusal = ""
        # Calls run inside ``call``; a re-point waits for the running ones to
        # finish and holds new ones back, so a tool never sees its session
        # change underneath it.
        self._gate = asyncio.Condition()
        self._in_flight = 0
        self._repointing = False
        self._last_caller: CallerIdentity | None = None

    @asynccontextmanager
    async def call(
        self,
        mcp: FastMCP[ServerState],
        state: ServerState,
        caller: CallerIdentity,
    ) -> AsyncGenerator[None]:
        """Run one tool call pointed at *caller*'s session, start to finish."""
        async with self._gate:
            await self._gate.wait_for(lambda: not self._repointing)
            self._last_caller = caller
            off = state.checkout_off
            if (
                (off and self.attached)
                or (
                    not off
                    and (
                        state.bound_session_id != caller.session_id or not self.attached
                    )
                )
                or (
                    not state.follow_enablement
                    and state.bound_session_id != caller.session_id
                )
                or (state.served_by_biffd and not off and not self.named)
            ):
                self._repointing = True
                try:
                    await self._gate.wait_for(lambda: self._in_flight == 0)
                    if off and state.follow_enablement:
                        await self._detach(state)
                    else:
                        await self.attach(mcp, state, caller)
                finally:
                    self._repointing = False
                    self._gate.notify_all()
            self._in_flight += 1
        try:
            yield
        finally:
            async with self._gate:
                self._in_flight -= 1
                self._gate.notify_all()

    async def start_declared(self, policy: CallerPolicy) -> None:
        """Start the session Claude Code declared to this process, if any.

        The server is a long-lived subprocess, so without this it would hold
        no presence and no unread count until the first tool call.
        ``CLAUDE_CODE_SESSION_ID`` names only the *starting* session: it goes
        stale on ``/clear``, which the first stamped call corrects by
        re-pointing.  It is never read per call.  Absent or malformed means
        stay unbound.
        """
        async with self._gate:
            startup = policy.startup()
        with RelayLifecycle.startup():
            async with startup:
                pass

    async def attach(
        self,
        mcp: FastMCP[ServerState],
        state: ServerState,
        caller: CallerIdentity,
    ) -> None:
        """Bind *state* to *caller*'s session, then register and start tasks.

        Runs with no call in flight: from :meth:`call` or at startup.
        """
        changed = state.bound_session_id != caller.session_id
        if changed:
            # /clear or resume changed session_id in place: release the old
            # session before the server is pointed at the new one.
            await self._detach(state)
        state.bind(caller.routing)
        if state.checkout_off:
            return
        if state.served_by_biffd:
            await self._attach_beside_biffd(mcp, state, changed=changed)
            return
        if self.attached:
            return
        try:
            await self._register_and_start(mcp, state)
        except BaseException as exc:
            logger.error(
                "MCP session registration failed: %s at registration line %s",
                type(exc).__name__,
                extract_tb(exc.__traceback__, limit=2)[-1].lineno,
            )
            await _startup_cleanup(state, self, close_relay=False)
            self.tasks.clear()
            self.registered_names.clear()
            self.reaper = None
            if isinstance(exc, (RelayConnectError, TimeoutError)):
                raise
            if isinstance(exc, OSError):
                # A file or directory biff needs is unusable: say which.
                logger.error("cannot use a file: %s", exc, exc_info=exc)
                raise MCPError(INTERNAL_ERROR, f"cannot use a file: {exc}") from None
            if isinstance(exc, Exception):
                raise MCPError(INTERNAL_ERROR, "Internal server error") from None
            raise
        self.attached = True

    async def watch_enablement(
        self, mcp: FastMCP[ServerState], state: ServerState
    ) -> None:
        """Start or release presence when the checkout changes activation.

        A failure that repeats every pass is logged once per distinct cause, and
        again after a pass that succeeds.
        """
        told: tuple[type[Exception], str] | None = None
        while True:
            await asyncio.sleep(2)
            async with self._gate:
                if self._in_flight or self._repointing:
                    continue
                try:
                    await self._sync_activation(mcp, state)
                except Exception as exc:
                    cause = (type(exc), str(exc))
                    if cause != told:
                        told = cause
                        logger.exception("Could not reconcile checkout activation")
                else:
                    told = None

    async def _sync_activation(
        self, mcp: FastMCP[ServerState], state: ServerState
    ) -> None:
        if state.checkout_off:
            await self._detach(state)
        elif not self.attached and self._last_caller is not None:
            with RelayLifecycle.startup():
                await self.attach(mcp, state, self._last_caller)

    async def _detach(self, state: ServerState) -> None:
        """Stop the attached session's tasks and release what it registered."""
        if not self.attached:
            return
        self.shutdown.set()  # no poller restart from here on
        if state.served_by_biffd:
            await self._detach_beside_biffd(state)
            return
        reaper = self.reaper
        tasks = [t for t in self.tasks if t is not reaper]
        old_key, old_tty_name = state.session_key, _descriptions.get_tty_name()
        if reaper is not None:
            reaper.cancel()
            await asyncio.gather(reaper, return_exceptions=True)
        await _run_cleanup_steps(
            [
                lambda: _append_logout_event(state),
                lambda: _shutdown_tasks(self.shutdown, tasks),
                lambda: _release_session(
                    state,
                    user=state.config.user,
                    session_key=old_key,
                    tty_name=old_tty_name,
                ),
                lambda: _cleanup_action(lambda: _remove_active_markers(state)),
                lambda: self._finish_detach(state),
                lambda: _cleanup_action(
                    lambda: _remove_unread_files(state.unread_path)
                ),
            ]
        )

    async def _detach_beside_biffd(self, state: ServerState) -> None:
        """Stop a daemon-held session's poller; biffd keeps its row and files.

        The relay gate closes with it: the next session's hello has not been
        answered, so no dial may ride on the old session's accept.
        """
        state.relay_gate.close()
        reaper = self.reaper
        if reaper is not None:
            reaper.cancel()
            await asyncio.gather(reaper, return_exceptions=True)
        tasks = [t for t in self.tasks if t is not reaper]
        await _run_cleanup_steps(
            [
                lambda: _shutdown_tasks(self.shutdown, tasks),
                lambda: self._finish_detach(state),
            ]
        )
        self.named = False  # the next attach asks biffd for the name again

    async def _finish_detach(self, state: ServerState) -> None:
        self.tasks.clear()
        self.reaper = None
        self.registered_names.clear()
        self.shutdown = asyncio.Event()
        self.attached = False
        if state.follow_enablement:
            try:
                if state.activation_detached is not None:
                    await state.activation_detached()
                else:
                    await state.emitter.reset()
            finally:
                object.__setattr__(state, "bound_session_id", None)

    async def _attach_beside_biffd(
        self, mcp: FastMCP[ServerState], state: ServerState, *, changed: bool
    ) -> None:
        """Give a session biffd holds what it still needs in this process.

        biffd registered the session and keeps its row, so nothing registers,
        heartbeats, reaps or releases here.  The tty name is biffd's to give, and
        is asked again for every new session; the descriptions and their poller
        are this process's.  Credentials go only to the relay biffd was seeded
        with, and only a hello biffd accepted proves this process's relay settings
        are those: until the tty name has come back, nothing here touches a relay.

        Raises:
            BiffdRefusedError: biffd did not accept this process, so the call fails
                once with biffd's own words; the next call asks again.
        """
        if changed:
            self.named = False  # a new session has a new name
        if not self.named:
            try:
                name = await state.biffd_tty_name()
            except ToolError as exc:
                if str(exc) != self.refusal:  # once per cause, until one succeeds
                    logger.warning("biffd has not accepted this session: %s", exc)
                    self.refusal = str(exc)
                raise BiffdRefusedError(str(exc)) from exc
            self.refusal = ""
            state.accept_biffd()
            if name:  # no row yet answers "": never name it, ask again next call
                _descriptions.set_tty_name(name)
                state.talk.set_tty_name(name)
                self.named = True
        if not self.attached:
            await _descriptions.refresh_read_messages(mcp, state)
            PollerSupervisor(self, mcp, state).start()  # its first pass shows a wall
            self.attached = True

    async def _register_and_start(
        self, mcp: FastMCP[ServerState], state: ServerState
    ) -> None:
        final_name = await RelayLifecycle.register(state, self.registered_names.append)
        _descriptions.set_tty_name(final_name)
        state.talk.set_tty_name(final_name)
        logger.info("Session ready: %s (%s)", state.tty, final_name)

        await _descriptions.refresh_read_messages(mcp, state)
        await _descriptions.refresh_wall(mcp, state)

        # Reap sentinels FIRST so orphan detection sees clean KV state.
        await SentinelReaper.reap(state)
        sessions = await state.relay.get_sessions()
        await _append_login_event(state, final_name)
        await _close_orphaned_logins(state, sessions)

        PollerSupervisor(self, mcp, state).start()
        self.tasks.append(asyncio.create_task(_heartbeat_loop(state, self.shutdown)))
        self.tasks.append(asyncio.create_task(_kv_watcher_loop(state, self.shutdown)))


def create_server(
    state: ServerState, *, default_caller: CallerIdentity | None = None
) -> ChannelServer[ServerState]:
    """Create a FastMCP server with all biff tools registered.

    The returned server is ready to run via ``mcp.run(transport=...)``.
    Starts a background inbox poller that keeps the tool description
    and status file in sync with incoming messages.

    Args:
        state: The process configuration and session resources.
        default_caller: Explicit launch identity for unstamped calls and startup.
    """
    live = _LiveSession()

    @asynccontextmanager
    async def lifespan(_mcp: FastMCP[ServerState]) -> AsyncGenerator[ServerState]:
        if state.dormant and not state.follow_enablement:
            try:
                yield state
            finally:
                _remove_unread_files(state.unread_path)
            return
        async with _active_lifespan(state, live) as ctx:
            await live.start_declared(startup_policy)
            observer = (
                asyncio.create_task(live.watch_enablement(mcp, state))
                if state.follow_enablement
                else None
            )
            try:
                yield ctx
            finally:
                if observer is not None:
                    observer.cancel()
                    await asyncio.gather(observer, return_exceptions=True)

    mcp = ChannelServer[ServerState](
        "biff",
        instructions=(
            "Biff is a communication tool for software engineers. "
            "Use these tools to send messages, check presence, "
            "and coordinate with your team.\n\n"
            "All biff tool output is pre-formatted plain text using unicode "
            "characters for alignment. Always emit biff output verbatim — "
            "never reformat, never convert to markdown tables, never wrap "
            "in code fences or boxes.\n\n"
            "HOW YOU RECEIVE (biff is passive/pull). Incoming talk invites, "
            "talk messages, and /write mail are held on the server and surface "
            "by MUTATING TOOL DESCRIPTIONS: the `talk` tool gains a leading "
            "'[TALK] ...' and `read_messages` gains '(N unread)'. Both fire "
            "tools/list_changed. NOTHING wakes you between turns — you only "
            "notice a changed description on your NEXT activity.\n\n"
            "One command, multiple forms: `/biff:read 5m` starts polling every "
            "5m (sets the server cadence and schedules a recurring model check); "
            "`/biff:read n` stops; `/biff:read status` shows config; bare "
            "`/biff:read` checks now. Run `/biff:read 1m` once to stay "
            "responsive. The no-arg check inspects those two descriptions and "
            "pulls ONLY when a marker is present — a description-check, not a "
            "blind call. When `talk` shows '[TALK]', call `talk_read` (pending "
            "invites + real-time messages); when `read_messages` shows "
            "'(N unread)', call `read_messages` (mail). Reply with `talk` or "
            "`write`. Cadence: talk is real-time (~1m); mail is async "
            "(~5-10m)."
        ),
        lifespan=lifespan,
    )

    def accept_caller(
        caller: CallerIdentity,
    ) -> AbstractAsyncContextManager[None]:
        return live.call(mcp, state, caller)

    startup_policy = CallerPolicy(accept_caller, default_caller)
    policy = CallerPolicy(
        lambda caller: RelayLifecycle.tool_call(accept_caller(caller)), default_caller
    )
    mcp.configure_transport(state.tool_events, _SessionCaptureMiddleware(), policy)
    if state.follow_enablement:
        mcp.add_middleware(CheckoutMiddleware(state))
    mcp.attach_emitter(state.emitter)
    register_all_tools(mcp, state)
    mcp.attach_channel_tools(lambda: register_channel_tools(mcp, state))
    return mcp
