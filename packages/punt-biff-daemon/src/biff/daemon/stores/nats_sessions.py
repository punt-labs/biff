"""Session presence rows of a NATS relay: write, read, heartbeat and discover."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING

from nats.errors import Error as NatsError
from nats.js.errors import BucketNotFoundError, KeyNotFoundError, NotFoundError
from pydantic import ValidationError

from biff.daemon.domain.session_edit import SessionChangedError, SessionEdit
from biff.daemon.stores.nats_tty_names import NatsTtyNames
from biff.wire.models import UserSession
from biff.wire.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

__all__ = ["RESERVED_KV_NAMESPACES", "NatsSessions"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")

# KV key namespaces reserved for a future end-to-end encryption feature
# (DES-016). Session keys are {repo}.{user}.{tty}; these prefixes are not
# sessions.
# Name reservations live in a separate ``biff-names`` bucket, so "name"
# does not belong here — it would silently block a user named "name".
RESERVED_KV_NAMESPACES: frozenset[str] = frozenset({"key"})


class NatsSessions(NatsTtyNames):
    """The sessions a NATS relay holds in its KV bucket, one row per ``user.tty``.

    A mixin of the relay.  The bucket's TTL expires a row nobody refreshes, so a
    heartbeat is what keeps a session alive.
    """

    __slots__ = ()

    # Session keys for which heartbeat() has already logged a missing-session
    # warning -- caps the warning at once per key rather than once per heartbeat
    # tick, which runs on a fixed interval forever.
    _heartbeat_missing_warned: set[str]

    async def update_session(self, session: UserSession) -> None:
        """Store session in KV using ``{user}.{tty}`` key."""
        kv_key = self._kv_key(build_session_key(session.user, session.tty))
        _, kv = await self._link.ensure_connected()
        await self._link.tracked(
            "kv.put", kv.put(kv_key, session.model_dump_json().encode())
        )

    async def get_session(self, session_key: str) -> UserSession | None:
        """Read a single session from KV by ``{user}:{tty}`` key."""
        kv_key = self._kv_key(session_key)
        _, kv = await self._link.ensure_connected()
        try:
            entry = await self._link.tracked("kv.get", kv.get(kv_key))
            if entry.value is None:
                return None
            return UserSession.model_validate_json(entry.value)
        except (KeyNotFoundError, BucketNotFoundError):
            return None

    def _warn_heartbeat_missing_once(self, session_key: str) -> None:
        """Warn once per session key that heartbeat found no session.

        A session vanishing under a running heartbeat loop is anomalous --
        warn once per key, not on every tick, since the loop runs on a
        fixed interval for the life of the process.
        """
        if session_key not in self._heartbeat_missing_warned:
            self._heartbeat_missing_warned.add(session_key)
            logger.warning("Heartbeat found no session; skipping")

    async def heartbeat(self, session_key: str, at: datetime | None = None) -> None:
        """Update ``last_active`` for an existing session; skip a missing one.

        A missing row (expired, deleted, not yet created) is skipped: writing a
        bare ``UserSession`` would destroy tty_name, plan and hostname.  Only
        ``last_active`` moves, and ``last_tool_at`` only forward to *at*.  The
        write fails if the row changed since the read and is retried, so a plan
        saved in between survives; one skipped tick is harmless (3-day TTL).
        """
        try:
            existing = await self.update_session_if(
                SessionEdit(session_key, lambda row: row.beat(at))
            )
        except (ValidationError, ValueError):
            # INFO: runs in the background loop and must not print into the
            # interactive REPL; biff.log records the anomaly.
            logger.info("Corrupt session, skip heartbeat")
            return
        except SessionChangedError:
            logger.info("Session changed concurrently, skip heartbeat")
            return
        if existing is None:
            self._warn_heartbeat_missing_once(session_key)
            return  # No session to heartbeat
        self._heartbeat_missing_warned.discard(session_key)
        # Refresh TTY name reservation to prevent TTL expiry (DES-035).
        if existing.tty_name:
            try:
                await self.refresh_tty_reservation(
                    existing.user, existing.tty_name, session_key
                )
            except Exception:
                # INFO: runs inside the background heartbeat; a transient
                # failure retries next tick.
                logger.info("Failed to refresh TTY name reservation", exc_info=True)

    async def get_sessions(self) -> list[UserSession]:
        """Return all sessions for this repo (NATS KV TTL handles expiry).

        Delegates to :meth:`_get_sessions_for_repo` with this relay's
        own repo name.
        """
        return await self._get_sessions_for_repo(self._repo_name)

    async def get_sessions_for_repos(self, repos: frozenset[str]) -> list[UserSession]:
        """Return sessions from multiple repos via parallel per-repo queries.

        Each repo gets its own ``stream_info`` call with a repo-scoped
        ``subjects_filter`` (``$KV.{bucket}.{repo}.>``), keeping all
        filtering server-side.  Results are merged and returned as a
        single list.  Used by cross-repo commands (``/who``, ``/finger``)
        when peers are configured (DES-030).
        """
        repo_results = await asyncio.gather(
            *(self._get_sessions_for_repo(repo) for repo in repos)
        )
        return [s for batch in repo_results for s in batch]

    async def discover_repos_for_org(self, org: str) -> frozenset[str]:
        """Discover repos with active sessions under an org prefix.

        Uses a single ``stream_info`` with ``subjects_filter`` scoped to
        the org's KV key prefix (``$KV.{bucket}.{org}__>``).  Returns
        repo names extracted from subject metadata — no session values
        are fetched (DES-034).

        Returns an empty frozenset on any error (transient NATS failures
        must not break startup).
        """
        try:
            return await self._discover_repos_for_org_inner(org)
        except NotFoundError:
            return frozenset()
        except Exception:
            # INFO: org discovery runs at session startup and is best-effort
            # (returns empty on any transient failure) — it must not print a
            # traceback into the interactive REPL.  biff.log keeps
            # the full detail.
            logger.info("Org discovery failed for %s", org, exc_info=True)
            return frozenset()

    async def discover_repos_for_orgs(self, orgs: Iterable[str]) -> frozenset[str]:
        """Discover the repos of every org in *orgs* concurrently (DES-034)."""
        names = tuple(orgs)
        logger.debug("Org discovery: %s in bucket %s", names, self._kv_bucket)
        found = await asyncio.gather(*map(self.discover_repos_for_org, names))
        return frozenset[str]().union(*found)

    async def _discover_repos_for_org_inner(self, org: str) -> frozenset[str]:
        """Inner implementation — may raise on NATS errors."""
        js, _ = await self._link.ensure_connected()
        kv_stream = f"KV_{self._kv_bucket}"
        kv_prefix = f"$KV.{self._kv_bucket}."
        # org = "punt-labs", repos are keyed as "punt-labs__biff.user.tty"
        # Filter: $KV.biff-sessions.punt-labs__> matches all repos under this org
        org_filter = f"{kv_prefix}{org}__>"
        info = await self._link.tracked(
            "stream_info",
            js.stream_info(kv_stream, subjects_filter=org_filter),
        )
        if not info.state.subjects:
            return frozenset()
        repos: set[str] = set()
        for subject in info.state.subjects:
            key = subject.removeprefix(kv_prefix)
            parts = key.split(".", maxsplit=2)
            if len(parts) < 2:
                continue
            repo = parts[0]
            if parts[1] in RESERVED_KV_NAMESPACES:
                continue
            repos.add(repo)
        return frozenset(repos)

    async def _get_sessions_for_repo(self, repo: str) -> list[UserSession]:
        """Return sessions for a single repo (server-side filtered).

        Catches all errors and returns an empty list on failure so that
        a transient error on one peer repo does not take down the entire
        ``get_sessions_for_repos`` call.
        """
        try:
            return await self._get_sessions_for_repo_inner(repo)
        except NotFoundError:
            return []
        except Exception:
            # INFO: a transient peer-repo query failure returns [] and
            # self-recovers on the next call — it must not print a traceback
            # into the interactive REPL.  biff.log keeps the detail.
            logger.info("Failed to query sessions for repo %s", repo, exc_info=True)
            return []

    async def _get_sessions_for_repo_inner(self, repo: str) -> list[UserSession]:
        """Inner implementation — may raise on NATS errors."""
        js, kv = await self._link.ensure_connected()
        kv_stream = f"KV_{self._kv_bucket}"
        kv_prefix = f"$KV.{self._kv_bucket}."
        repo_filter = f"{kv_prefix}{repo}.>"
        info = await self._link.tracked(
            "stream_info",
            js.stream_info(kv_stream, subjects_filter=repo_filter),
        )
        if not info.state.subjects:
            return []
        session_keys: list[str] = []
        for subject in info.state.subjects:
            key = subject.removeprefix(kv_prefix)
            parts = key.split(".", maxsplit=2)
            if len(parts) != 3 or parts[0] != repo:
                continue
            if parts[1] in RESERVED_KV_NAMESPACES:
                continue
            session_keys.append(key)

        async def _get_session(key: str) -> UserSession | None:
            try:
                entry = await kv.get(key)
                if entry.value is None:
                    return None
                return UserSession.model_validate_json(entry.value)
            except (KeyNotFoundError, ValidationError, ValueError):
                return None

        results = await asyncio.gather(*(_get_session(k) for k in session_keys))
        return [s for s in results if s is not None]

    async def delete_session(self, session_key: str) -> None:
        """Remove a session from KV storage and its inbox consumer."""
        kv_key = self._kv_key(session_key)
        js, kv = await self._link.ensure_connected()
        with suppress(KeyNotFoundError, BucketNotFoundError):
            await kv.delete(kv_key)
        # Delete the per-session inbox consumer.  fetch() already deletes
        # its consumer after use; this catches the case where a session ends
        # without a final fetch.  The user-level consumer (userinbox-{user})
        # is likewise deleted by fetch_user_inbox(); inactive_threshold is
        # the safety net for consumers orphaned by crashes.
        try:
            await js.delete_consumer(self._stream_name, self._durable_name(session_key))
        except NotFoundError:
            pass  # Already deleted by fetch() — expected.
        except (TimeoutError, NatsError) as exc:
            # INFO: the consumer auto-expires (inactive_threshold), so this
            # teardown-path failure is self-healing and must not print into
            # the interactive REPL.
            logger.info(
                "Consumer cleanup failed (will auto-expire): %s", type(exc).__name__
            )
