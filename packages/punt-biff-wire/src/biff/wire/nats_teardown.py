"""Close a NATS connection without letting teardown noise escape."""

from __future__ import annotations

import asyncio
import logging
import ssl
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from nats.aio.client import Client as NatsClient

__all__ = ["NatsTeardown"]

_logger = logging.getLogger(__name__)

# Bounds nc.close()'s wait_closed() so a half-open socket can't hold
# _connect_lock (taken by _force_reconnect) and freeze biffd's ArrivalPoll and
# heartbeat; the client is being discarded, so abandoning it is safe.
_TEARDOWN_TIMEOUT = 5.0


@final
class NatsTeardown:
    """Closes a connection that is being discarded."""

    __slots__ = ()

    @staticmethod
    async def close(nc: NatsClient) -> None:
        """Close a NATS connection, suppressing Python 3.14+ SSL teardown errors.

        Python 3.14 raises ``ssl.SSLError: APPLICATION_DATA_AFTER_CLOSE_NOTIFY``
        when the server sends data after the TLS close_notify.  This is harmless
        during intentional teardown — the connection is going away regardless.

        The wait is bounded by ``_TEARDOWN_TIMEOUT``: nats-py's ``close()`` ends in
        an unbounded ``wait_closed()`` that a half-open socket can stall, and
        ``_force_reconnect`` calls this while holding ``_connect_lock``.  The
        client is being discarded, so abandoning a close that will not finish costs
        only the socket's own eventual cleanup, whereas a hung lock freezes every
        slow-path caller.
        """
        try:
            async with asyncio.timeout(_TEARDOWN_TIMEOUT):
                await nc.close()
        except TimeoutError:
            _logger.warning(
                "NATS client close did not finish within %.1fs — abandoning it",
                _TEARDOWN_TIMEOUT,
            )
        except ssl.SSLError as exc:
            if "APPLICATION_DATA_AFTER_CLOSE_NOTIFY" not in str(exc):
                raise
