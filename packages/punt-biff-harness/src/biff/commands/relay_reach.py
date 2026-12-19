"""Whether a NATS relay accepts a connection, for ``biff doctor``."""

from __future__ import annotations

import asyncio
import logging
from importlib import import_module
from typing import TYPE_CHECKING, Self, final

from nats.aio.client import Client as NatsClient
from nats.errors import Error as NatsError

from biff.wire.nats_teardown import NatsTeardown

if TYPE_CHECKING:
    from biff.wire.models import RelayAuth

__all__ = ["RelayReach"]

# nkeys ships no type information, so the class that nats.py raises for a bad
# seed is read off the module instead of imported by name.
_NKEYS_ERROR: type[Exception] = import_module("nkeys").NkeysError

# What connecting can raise: the transport (OSError covers timeouts and TLS),
# nats.py's own errors, a seed or URL it cannot parse.  Each one means this
# relay cannot be reached with these settings; anything else is a bug.
_CONNECT_FAILURES = (NatsError, _NKEYS_ERROR, OSError, ValueError)


@final
class RelayReach:
    """Probes one NATS relay with a short timeout."""

    __slots__ = ("_auth", "_tls_handshake_first", "_url")

    _url: str
    # None is a relay that asks for no credentials, not a missing value.
    _auth: RelayAuth | None
    _tls_handshake_first: bool

    def __new__(
        cls, url: str, auth: RelayAuth | None, *, tls_handshake_first: bool
    ) -> Self:
        """Probe the relay at *url*, signing in with *auth* when it needs it."""
        self = super().__new__(cls)
        self._url = url
        self._auth = auth
        self._tls_handshake_first = tls_handshake_first
        return self

    async def connects(self) -> bool:
        """Attempt a NATS connection with a short timeout.

        Retries once after 500ms on failure to handle cold DNS cache
        (first run after install).  Suppresses nats.py ERROR log on
        the first attempt so a transient DNS timeout doesn't produce
        a scary traceback.

        Never raises a redacted ``RelayConnectError`` here -- the raw
        ``nats.connect()`` failure is caught, its occurrence noted for the
        retry loop, and discarded; no exception object carrying the URL or
        auth kwargs ever needs to escape this function's boundary, so there is
        nothing to redact.
        """
        nats_logger = logging.getLogger("nats")
        saved_level = nats_logger.level

        for attempt in range(2):
            # Suppress nats.py ERROR on first attempt — transient DNS
            # timeout produces a traceback that looks like a real failure.
            if attempt == 0:
                nats_logger.setLevel(logging.CRITICAL)
            # Rebuilt fresh each iteration -- clearing it after attempt 0's
            # failure must not starve the retry of its auth kwargs.
            auth_kwargs: dict[str, str] = (
                dict(self._auth.as_nats_kwargs()) if self._auth else {}
            )
            connected = False
            try:
                try:
                    nc = NatsClient()
                    await nc.connect(
                        self._url,
                        connect_timeout=3,
                        token=auth_kwargs.get("token"),
                        nkeys_seed=auth_kwargs.get("nkeys_seed"),
                        user_credentials=auth_kwargs.get("user_credentials"),
                        tls_handshake_first=self._tls_handshake_first,
                    )
                finally:
                    auth_kwargs.clear()
            except _CONNECT_FAILURES:
                if attempt == 0:
                    await asyncio.sleep(0.5)
            else:
                connected = True
                await NatsTeardown.close(nc)
            finally:
                if attempt == 0:
                    nats_logger.setLevel(saved_level)
            if connected:
                return True
        return False
