"""NATS-backed relay using JetStream for messages and KV for sessions.

``NatsRelay`` implements the :class:`~biff.daemon.domain.relay_port.Relay` protocol
using:

- **NATS KV** (``biff-sessions`` bucket) for session/presence data
  with TTL-based expiry.  Keys are ``{repo}.{user}.{tty}``.
- **NATS JetStream** (``biff-inbox`` stream) with ``WORK_QUEUE``
  retention for POP message semantics.  Two subject levels:

  - User inbox: ``biff.{repo}.inbox.{user}`` (broadcast)
  - TTY inbox:  ``biff.{repo}.inbox.{user}.{tty}`` (targeted)

Three shared streams total (DES-016).  Repos are isolated by subject
hierarchy (``biff.{repo}.inbox.>``) and KV key prefix (``{repo}.``),
not by separate NATS resources.  This eliminates the per-repo stream
scaling wall (25-stream Synadia Cloud limit hit at 8 repos).

Messages are consumed (deleted) on :meth:`fetch`; :meth:`mark_read` is a
no-op.  :meth:`get_unread_summary` uses ``stream_info()`` for counts
only — zero consumers created (DES-015).
"""

from __future__ import annotations

import logging
from contextlib import suppress
from typing import TYPE_CHECKING, Self, TypedDict, Unpack

from nats.js.errors import NotFoundError

from biff.daemon.stores.nats_connection import NatsSupport
from biff.daemon.stores.nats_connector import NatsTarget
from biff.daemon.stores.nats_health import ConnectionHealth
from biff.daemon.stores.nats_inbox import NatsInbox
from biff.daemon.stores.nats_link import NatsLink
from biff.daemon.stores.nats_missing import MissingStore
from biff.daemon.stores.nats_provision import NatsProvision
from biff.daemon.stores.nats_sessions import NatsSessions
from biff.daemon.stores.nats_wtmp_wall import NatsHistory, NatsWall
from biff.wire.models import RelayAuth

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient

__all__ = ["NatsRelay"]

logger = logging.getLogger(__name__)

_FETCH_SETTLE_TIMEOUT = 5.0  # close() waits this long for mail a fetch consumed

# Default stream prefix (DES-016).  Tests override via stream_prefix="biff-dev".
_DEFAULT_STREAM_PREFIX = "biff"


class _RelayOptions(TypedDict, total=False):
    """The keyword options of :class:`NatsRelay`, each with a default."""

    tls_handshake_first: bool
    name: str
    repo_name: str
    stream_prefix: str


class NatsRelay(NatsInbox, NatsSessions, NatsHistory, NatsWall):
    """NATS-backed relay with JetStream messages and KV sessions.

    Each concern of the :class:`~biff.daemon.domain.relay_port.Relay` protocol
    is a mixin in ``biff.daemon.stores``: delivery, the inbox, the session
    rows, tty names, session history and the wall.  The connection is not a
    mixin: this class owns one
    :class:`~biff.daemon.stores.nats_link.NatsLink` and the mixins reach the
    connection through it.  This class holds the state they share and ends the
    relay's use.  All infrastructure (KV
    bucket, stream) is provisioned lazily on the first method call.  Repeated
    calls are idempotent.
    """

    def __new__(
        cls,
        url: str = "nats://localhost:4222",
        auth: RelayAuth | None = None,
        **options: Unpack[_RelayOptions],
    ) -> Self:
        """Create a relay for *url*; it dials on the first call that needs it."""
        if unknown := options.keys() - _RelayOptions.__annotations__.keys():
            msg = f"NatsRelay() got unexpected keyword options: {sorted(unknown)}"
            raise TypeError(msg)
        stream_prefix = options.get("stream_prefix", _DEFAULT_STREAM_PREFIX)
        # Validate stream_prefix -- must be a simple alphanumeric-dash token.
        # Dots, wildcards, or spaces would break NATS subject routing.
        if not stream_prefix or not all(c.isalnum() or c == "-" for c in stream_prefix):
            msg = (
                f"stream_prefix must be non-empty alphanumeric-dash: {stream_prefix!r}"
            )
            raise ValueError(msg)
        self = super().__new__(cls)
        self._repo_name = repo_name = options.get("repo_name", "_default")
        self._setup = NatsSupport()
        self._health = ConnectionHealth(url)
        # Shared resource names (DES-016) -- constant across repos.
        # stream_prefix allows tests to isolate from production streams.
        provisioner = NatsProvision(stream_prefix, self._setup)
        self._link = NatsLink(
            NatsTarget(
                url=url,
                auth=auth,
                name=options.get("name", "biff"),
                tls_handshake_first=options.get("tls_handshake_first", False),
            ),
            provisioner,
            self._health,
            self._setup,
        )
        self._stream_name = provisioner.stream_name
        self._kv_bucket = provisioner.kv_bucket
        self._wtmp_stream = provisioner.wtmp_stream
        self._names_bucket = provisioner.names_bucket
        # Subject prefixes -- repo-specific within shared streams.
        self._stream_prefix = stream_prefix
        self._subject_prefix = f"{stream_prefix}.{repo_name}.inbox"
        self._wtmp_prefix = f"{stream_prefix}.{repo_name}.wtmp"
        self._fetches = set()
        self._missing = MissingStore(logger)
        self._heartbeat_missing_warned = set()
        return self

    @property
    def total_attempts(self) -> int:
        """Cumulative tracked-request attempts since server start."""
        return self._health.total_attempts

    @property
    def total_timeouts(self) -> int:
        """Cumulative tracked-request timeouts since server start."""
        return self._health.total_timeouts

    @property
    def connection_generation(self) -> int:
        """Monotonic per-dial token — bumps once per *new* client."""
        return self._link.generation

    async def get_nc(self) -> NatsClient:
        """Return the raw NATS client, connecting if necessary."""
        return await self._link.get_nc()

    async def flush(self, *, timeout: int = 2) -> None:
        """Flush pending NATS publishes to the server."""
        await self._link.flush(timeout=timeout)

    async def purge_data(self) -> None:
        """Purge this repo's data from shared streams without deleting infrastructure.

        Subject-filtered purge (DES-016): only removes KV keys and
        messages belonging to this repo, leaving other repos' data
        intact.  Keeps the shared bucket and streams themselves.

        Purges the underlying KV stream (``KV_{bucket}``) directly
        instead of calling ``kv.keys()`` which creates an ephemeral
        consumer via ``kv.watch()`` — those leak on long-lived
        connections.
        """
        js, _ = await self._link.ensure_connected()
        kv_stream = f"KV_{self._kv_bucket}"
        kv_subject = f"$KV.{self._kv_bucket}.{self._repo_name}.>"
        with suppress(NotFoundError):
            await js.purge_stream(kv_stream, subject=kv_subject)
        # Name reservations (biff-names) are global, not repo-scoped —
        # purge_data must not touch them. Names expire via KV TTL.
        with suppress(NotFoundError):
            await js.purge_stream(
                self._stream_name, subject=f"{self._subject_prefix}.>"
            )
        with suppress(NotFoundError):
            await js.purge_stream(self._wtmp_stream, subject=f"{self._wtmp_prefix}.>")

    async def close(self) -> None:
        """Close the NATS connection and release resources — permanently.

        Waits for the mail a fetch has consumed, then closes the link, after
        which nothing redials (see :meth:`NatsLink.close`).
        """
        await self._settle_fetches(_FETCH_SETTLE_TIMEOUT)
        await self._link.close()
