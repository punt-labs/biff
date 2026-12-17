"""Provision the JetStream streams and KV buckets of a NATS relay."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, Self, cast

from nats.js.api import RetentionPolicy, StreamConfig
from nats.js.errors import BadRequestError, NotFoundError

from biff.daemon.stores.nats_missing import StoreMissingError

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient
    from nats.js.client import JetStreamContext
    from nats.js.kv import KeyValue

    from biff.daemon.stores.nats_connection import NatsSupport
    from biff.daemon.stores.nats_jetstream_setup import JetStreamSetup

__all__ = ["NatsProvision"]

# The log lines carry the relay's name, which operators and tests filter on.
logger = logging.getLogger("biff.nats_relay")

_KV_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB — shared bucket, all repos' sessions
_STREAM_MAX_BYTES = 100 * 1024 * 1024  # 100 MiB — shared stream, all repos' messages
# The window in which the server drops a publish whose Nats-Msg-Id it has seen.
# The daemon's spill files mail back under an id derived from the original's, and
# retries run every few minutes, so the default 2 minutes is too short.  A stream
# that already exists keeps the window it was created with.
_INBOX_DUPLICATE_WINDOW_SECONDS = 15 * 60.0
_WTMP_MAX_AGE = 30 * 24 * 60 * 60  # 30 days in seconds


class _JetStreamSource(Protocol):
    """The part of the NATS client that hands out a JetStream context.

    nats-py declares ``jetstream(**opts)`` without annotations, so the client's
    own signature is unknown to the type checkers.
    """

    def jetstream(self) -> JetStreamContext: ...


class NatsProvision:
    """Create the shared streams and buckets a relay uses, on a new connection.

    The shared names derive from one stream prefix (DES-016).  Shared
    infrastructure is never deleted and recreated; a config that differs from
    what exists is used as it is.
    """

    _stream_prefix: str
    _setup: NatsSupport

    def __new__(cls, stream_prefix: str, setup: NatsSupport) -> Self:
        """Create the provisioner of the resources named by *stream_prefix*."""
        self = super().__new__(cls)
        self._stream_prefix = stream_prefix
        self._setup = setup
        return self

    @property
    def stream_name(self) -> str:
        """The shared inbox stream."""
        return f"{self._stream_prefix}-inbox"

    @property
    def kv_bucket(self) -> str:
        """The shared sessions bucket."""
        return f"{self._stream_prefix}-sessions"

    @property
    def wtmp_stream(self) -> str:
        """The shared session-history stream."""
        return f"{self._stream_prefix}-wtmp"

    @property
    def names_bucket(self) -> str:
        """The shared TTY-name reservations bucket."""
        return f"{self._stream_prefix}-names"

    async def provision(
        self, nc: NatsClient
    ) -> tuple[JetStreamContext, KeyValue, KeyValue]:
        """Provision JetStream, the KV buckets, and the inbox stream on *nc*.

        Run under a timeout by the link so a disconnected connection cannot
        block relay callers indefinitely.
        Returns ``(js, sessions_kv, names_kv)``.
        """
        source: _JetStreamSource = cast("_JetStreamSource", nc)
        js = source.jetstream()
        setup = cast("JetStreamSetup", js)

        # KV bucket for sessions — shared across all repos (DES-016).
        # TTL auto-purges truly stale entries.  Never delete-recreate
        # shared infrastructure; use the existing bucket on config
        # mismatch.
        kv_config = self._setup.key_value_config(self.kv_bucket, _KV_MAX_BYTES)
        try:
            kv = await setup.create_key_value(config=kv_config)
        except BadRequestError:
            logger.info(
                "Shared KV bucket %s config differs, using as-is",
                self.kv_bucket,
            )
            kv = await setup.key_value(self.kv_bucket)

        # Inbox stream — shared WORK_QUEUE with wildcard subjects
        # (DES-016).  Never delete-recreate shared infrastructure.
        stream_config = StreamConfig(
            name=self.stream_name,
            subjects=[f"{self._stream_prefix}.*.inbox.>"],
            retention=RetentionPolicy.WORK_QUEUE,
            max_bytes=_STREAM_MAX_BYTES,
            duplicate_window=_INBOX_DUPLICATE_WINDOW_SECONDS,
        )
        try:
            await setup.add_stream(config=stream_config)
        except BadRequestError as refused:
            # Refused both for a config that differs from the stream that is
            # there (reuse it) and for a stream the server will not create at
            # all, such as one whose subjects another stream holds: then fail
            # with the server's reason, not later reads with "missing".
            try:
                await setup.stream_info(self.stream_name)
            except NotFoundError as missing:
                msg = (
                    f"stream {self.stream_name} could not be created: "
                    f"{refused.description or refused}"
                )
                raise StoreMissingError(msg) from missing
            logger.info(
                "Shared stream %s config differs, using as-is",
                self.stream_name,
            )

        # KV bucket for TTY name reservations — shared across all repos (DES-035).
        # Separate from sessions: no repo prefix in keys, 1 MiB max.
        names_config = self._setup.key_value_config(self.names_bucket, 1 * 1024 * 1024)
        try:
            names_kv = await setup.create_key_value(config=names_config)
        except BadRequestError:
            logger.info(
                "Shared names KV bucket %s config differs, using as-is",
                self.names_bucket,
            )
            names_kv = await setup.key_value(self.names_bucket)

        return js, kv, names_kv

    async def provision_wtmp(self, js: JetStreamContext) -> bool:
        """Provision the shared wtmp stream; return whether session history exists.

        Non-fatal: any provisioning failure returns ``False`` but leaves
        core messaging fully operational.  Never delete-recreate
        shared infrastructure (DES-016).
        """
        wtmp_config = StreamConfig(
            name=self.wtmp_stream,
            subjects=[f"{self._stream_prefix}.*.wtmp.>"],
            retention=RetentionPolicy.LIMITS,
            max_bytes=_STREAM_MAX_BYTES,
            max_age=_WTMP_MAX_AGE,
        )
        try:
            await cast("JetStreamSetup", js).add_stream(config=wtmp_config)
        except BadRequestError as exc:
            if "maximum number of streams" in str(exc):
                # INFO: wtmp degrades gracefully (session history disabled),
                # core messaging is unaffected — a background provisioning
                # event that must stay off the CLI terminal.
                logger.info("Wtmp stream unavailable: %s", exc)
                return False
            # Shared stream config differs — use as-is.
            logger.info(
                "Shared wtmp stream %s config differs, using as-is",
                self.wtmp_stream,
            )
        except Exception:
            # INFO: degrades gracefully; a background connect/reconnect event
            # that must not print into the interactive REPL.  The
            # traceback stays in biff.log for diagnosis.
            logger.info("Wtmp stream provisioning failed", exc_info=True)
            return False
        return True
