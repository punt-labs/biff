"""The buckets and streams every repository's relay shares, and their set-up."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, cast, final

from nats.js.api import RetentionPolicy, StreamConfig
from nats.js.errors import BadRequestError, NotFoundError

from biff.nats_missing import StoreMissingError

if TYPE_CHECKING:
    from nats.js.client import JetStreamContext
    from nats.js.kv import KeyValue

    from biff._nats_connection import NatsConnectionSetup

__all__ = ["INBOX_DUPLICATE_WINDOW_SECONDS", "Provisioned", "SharedStores"]

logger = logging.getLogger("biff.nats_relay")

_KV_MAX_BYTES = 10 * 1024 * 1024  # 10 MiB — shared bucket, all repos' sessions
_NAMES_MAX_BYTES = 1 * 1024 * 1024  # 1 MiB — TTY name reservations, no repo prefix
_STREAM_MAX_BYTES = 100 * 1024 * 1024  # 100 MiB — shared stream, all repos' messages
_WTMP_MAX_AGE = 30 * 24 * 60 * 60  # 30 days in seconds

# The window in which the server drops a publish whose Nats-Msg-Id it has seen.
# The daemon's spill files mail back under an id derived from the original's, and
# retries run every few minutes, so the default 2 minutes is too short.  A stream
# that already exists keeps the window it was created with.
INBOX_DUPLICATE_WINDOW_SECONDS = 15 * 60.0


@final
@dataclass(frozen=True, slots=True)
class Provisioned:
    """What setting up the shared stores yields."""

    sessions_kv: KeyValue
    names_kv: KeyValue
    wtmp_available: bool


@final
class SharedStores:
    """The shared buckets and streams of one stream prefix (DES-016).

    Their names are constant across repos; the prefix lets tests isolate from
    production.  Nothing shared is ever deleted and recreated: a store that
    exists with another config is used as it is.
    """

    __slots__ = ("_prefix", "_setup")

    _prefix: str
    _setup: NatsConnectionSetup

    def __new__(cls, prefix: str, setup: NatsConnectionSetup) -> Self:
        """Describe the stores of *prefix*, with bucket settings from *setup*."""
        self = super().__new__(cls)
        self._prefix = prefix
        self._setup = setup
        return self

    @property
    def inbox_stream(self) -> str:
        """The stream holding every repo's inbox mail."""
        return f"{self._prefix}-inbox"

    @property
    def sessions_bucket(self) -> str:
        """The bucket holding every repo's sessions."""
        return f"{self._prefix}-sessions"

    @property
    def names_bucket(self) -> str:
        """The bucket holding TTY name reservations (DES-035)."""
        return f"{self._prefix}-names"

    @property
    def wtmp_stream(self) -> str:
        """The stream holding session history."""
        return f"{self._prefix}-wtmp"

    async def provision(self, js: JetStreamContext) -> Provisioned:
        """Create or reuse every shared store on *js*.

        The four are independent and each needs one to two request round trips;
        one after another they cost seconds on a slow link, and every repository
        a daemon serves opens its own relay connection.  All four finish before
        an error is raised, so none is left running, and the first error in the
        order sessions, inbox, names is the one that propagates.

        Raises:
            StoreMissingError: The server refused to create the inbox stream
                and none exists.
        """
        outcomes = await asyncio.gather(
            self._sessions(js),
            self._inbox(js),
            self._names(js),
            self._wtmp(js),
            return_exceptions=True,
        )
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome
        sessions_kv, _inbox, names_kv, wtmp_available = outcomes
        return Provisioned(
            sessions_kv=cast("KeyValue", sessions_kv),
            names_kv=cast("KeyValue", names_kv),
            wtmp_available=cast("bool", wtmp_available),
        )

    async def _sessions(self, js: JetStreamContext) -> KeyValue:
        """Create or reuse the sessions bucket; its TTL purges stale entries."""
        config = self._setup.key_value_config(self.sessions_bucket, _KV_MAX_BYTES)
        try:
            return await js.create_key_value(  # pyright: ignore[reportUnknownMemberType]
                config=config,
            )
        except BadRequestError:
            logger.info(
                "Shared KV bucket %s config differs, using as-is", self.sessions_bucket
            )
            return await js.key_value(self.sessions_bucket)  # pyright: ignore[reportUnknownMemberType]

    async def _inbox(self, js: JetStreamContext) -> None:
        """Create or reuse the inbox stream: a WORK_QUEUE with wildcard subjects."""
        config = StreamConfig(
            name=self.inbox_stream,
            subjects=[f"{self._prefix}.*.inbox.>"],
            retention=RetentionPolicy.WORK_QUEUE,
            max_bytes=_STREAM_MAX_BYTES,
            duplicate_window=INBOX_DUPLICATE_WINDOW_SECONDS,
        )
        try:
            await js.add_stream(config=config)  # pyright: ignore[reportUnknownMemberType]
        except BadRequestError as refused:
            # Refused both for a config that differs from the stream that is
            # there (reuse it) and for a stream the server will not create at
            # all, such as one whose subjects another stream holds: then fail
            # with the server's reason, not later reads with "missing".
            try:
                await js.stream_info(self.inbox_stream)
            except NotFoundError as missing:
                msg = (
                    f"stream {self.inbox_stream} could not be created: "
                    f"{refused.description or refused}"
                )
                raise StoreMissingError(msg) from missing
            logger.info(
                "Shared stream %s config differs, using as-is", self.inbox_stream
            )

    async def _names(self, js: JetStreamContext) -> KeyValue:
        """Create or reuse the TTY name reservations bucket."""
        config = self._setup.key_value_config(self.names_bucket, _NAMES_MAX_BYTES)
        try:
            return await js.create_key_value(  # pyright: ignore[reportUnknownMemberType]
                config=config,
            )
        except BadRequestError:
            logger.info(
                "Shared names KV bucket %s config differs, using as-is",
                self.names_bucket,
            )
            return await js.key_value(self.names_bucket)  # pyright: ignore[reportUnknownMemberType]

    async def _wtmp(self, js: JetStreamContext) -> bool:
        """Create or reuse the wtmp stream; ``False``: history is unavailable.

        Non-fatal: any failure disables wtmp but leaves core messaging fully
        operational.
        """
        config = StreamConfig(
            name=self.wtmp_stream,
            subjects=[f"{self._prefix}.*.wtmp.>"],
            retention=RetentionPolicy.LIMITS,
            max_bytes=_STREAM_MAX_BYTES,
            max_age=_WTMP_MAX_AGE,
        )
        try:
            await js.add_stream(config=config)  # pyright: ignore[reportUnknownMemberType]
        except BadRequestError as exc:
            if "maximum number of streams" in str(exc):
                # INFO: wtmp degrades gracefully (session history disabled),
                # core messaging is unaffected — a background provisioning
                # event that must stay off the CLI terminal.
                logger.info("Wtmp stream unavailable: %s", exc)
                return False
            # Shared stream config differs — use as-is.
            logger.info(
                "Shared wtmp stream %s config differs, using as-is", self.wtmp_stream
            )
        except Exception:
            # INFO: degrades gracefully; a background connect/reconnect event
            # that must not print into the interactive REPL.  The
            # traceback stays in biff.log for diagnosis.
            logger.info("Wtmp stream provisioning failed", exc_info=True)
            return False
        return True
