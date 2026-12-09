"""NATS connection helpers: wake pokes, URL scrubbing and validation-error scrubbing."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Final, Protocol, Self, override
from urllib.parse import urlsplit

from nats.aio.client import Client as NatsClient
from pydantic import ValidationError

from biff._nats_connection import NatsConnectionSetup
from biff.relay_errors import RelayLog

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from nats.aio.msg import Msg


_logger = logging.getLogger(__name__)

# A request slower than this is logged at INFO; every request at DEBUG.  A relay
# on a healthy link answers well inside it, so a log with these lines names the
# requests that made a command slow, and a quiet log means the relay was fast.
_SLOW_REQUEST_SECONDS: Final = 1.0
_SUBJECT_TOKENS: Final = 4


class _TimedNatsClient(NatsClient):
    """Every key-value and stream operation is a request; this times each one."""

    @override
    async def request(
        self,
        subject: str,
        payload: bytes = b"",
        timeout: float = 0.5,
        old_style: bool = False,
        headers: dict[str, str] | None = None,
    ) -> Msg:
        """Send the request as the base client does, and log how long it took."""
        started = time.monotonic()
        try:
            return await super().request(
                subject, payload, timeout, old_style=old_style, headers=headers
            )
        finally:
            seconds = time.monotonic() - started
            level = logging.INFO if seconds >= _SLOW_REQUEST_SECONDS else logging.DEBUG
            # The first tokens name the operation; the rest may name a user or a
            # session, which a log line has no need to carry.
            kind = ".".join(subject.split(".")[:_SUBJECT_TOKENS])
            _logger.log(level, "relay request %s took %.1fs", kind, seconds)


class _Publisher(Protocol):
    """The one core-NATS operation a poke needs."""

    async def publish(self, subject: str, payload: bytes) -> None: ...


class NatsSupport(NatsConnectionSetup):
    """Diagnose connection attempts and publish wake pokes, logging their failures.

    A poke only starts a pass of another session's ``ArrivalPoll`` in biffd (via
    its ``PushFeed``), so a failure never reaches the caller; but the MCP process
    recomputes no unread count of its own, so the inbox poke is what prompts a
    sibling session's pass to see its count fall before the next interval pass.
    A relay outage logs a WARNING at onset, again every ten minutes, and once on
    recovery; a code bug logs at ERROR.
    """

    _pokes: RelayLog

    @staticmethod
    def client() -> NatsClient:
        """Return a client that logs each request slower than a second to the relay."""
        return _TimedNatsClient()

    def __new__(cls) -> Self:
        """Create a setup with no connection or poke failure in progress."""
        self = super().__new__(cls)
        self._pokes = RelayLog(logging.getLogger("biff.nats_relay"))
        return self

    async def poke(
        self,
        connect: Callable[[], Awaitable[_Publisher]],
        subject: Callable[[], str],
        what: str,
    ) -> None:
        """Publish an empty poke on ``subject()`` through the client *connect* gives."""
        try:
            nc = await connect()
            await nc.publish(subject(), b"1")
            self._pokes.recovered(what)
        except Exception as exc:  # noqa: BLE001 — notification is best-effort
            self._pokes.failed(what, exc)


class Scrub:
    """Render URLs and validation errors without leaking credentials or bodies."""

    @staticmethod
    def relay_url(url: str) -> str:
        """Return ``host[:port]`` from the first server in *url*, dropping creds.

        A NATS URL may embed ``user:pass@`` and may be a comma-separated
        cluster list. Never log or embed userinfo in a message -- log lines,
        warnings, and exception text must use this instead of the raw
        (credential-bearing) URL. Input without a ``scheme://`` or that does
        not parse yields a placeholder rather than echoing the raw URL.
        """
        first = url.split(",", 1)[0].strip()
        if "://" not in first:
            # Without a scheme a mistyped secret is indistinguishable from a
            # host, so nothing of it is shown.
            return "<unknown host>"
        try:
            parts = urlsplit(first)
            host, port = parts.hostname, parts.port
        except ValueError:
            return "<unknown host>"
        if host is None:
            return "<unknown host>"
        if ":" in host:  # IPv6 — bracket regardless of port
            host = f"[{host}]"
        return f"{host}:{port}" if port is not None else host

    @staticmethod
    def validation_error(exc: ValidationError | ValueError) -> str:
        """Render a validation failure without leaking the frame content.

        ``ValidationError.__str__`` embeds ``input_value`` — the raw frame body,
        which for a talk/mail frame is private plaintext.  Return only the field
        locations and error types, with input, url, and context stripped, so a
        poison-frame log line cannot leak a message body.  A plain ``ValueError``
        (no structured errors) degrades to its type name — never its message.

        Safe only for models whose validation-error ``loc`` cannot contain
        input-derived keys: no ``extra='forbid'`` and no dict-keyed fields.  On such
        a model ``loc`` would carry attacker-controlled key names and this would
        leak input — reuse elsewhere must re-verify that invariant.
        """
        if not isinstance(exc, ValidationError):
            return type(exc).__name__
        return "; ".join(
            f"{'.'.join(str(part) for part in err['loc'])}:{err['type']}"
            for err in exc.errors(
                include_input=False, include_url=False, include_context=False
            )
        )
