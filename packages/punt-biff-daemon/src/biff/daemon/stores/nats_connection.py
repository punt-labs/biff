"""NATS connection helpers: the wake poke and its diagnostics."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, Self

from biff.daemon.domain.relay_errors import RelayLog
from biff.daemon.stores._nats_connection import NatsConnectionSetup
from biff.wire.fault import Fault
from biff.wire.nats_teardown import NatsTeardown

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from nats.aio.client import Client as NatsClient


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

    def __new__(cls) -> Self:
        """Create a setup with no connection or poke failure in progress."""
        self = super().__new__(cls)
        # The log lines carry the relay's name, which operators and tests filter on.
        self._pokes = RelayLog(logging.getLogger("biff.nats_relay"))
        return self

    @staticmethod
    async def close(nc: NatsClient) -> None:
        """Close a client the relay is discarding; teardown noise stays inside."""
        await NatsTeardown.close(nc)

    async def poke(
        self,
        connect: Callable[[], Awaitable[_Publisher]],
        subject: Callable[[], str],
        what: str,
    ) -> None:
        """Publish an empty poke on ``subject()`` through the client *connect* gives."""
        # The poke runs after the JetStream publish succeeded, so a failure
        # here, a code bug included, must never reach the caller: it would
        # turn a delivered message into a failed deliver and a duplicate
        # retry.  EpisodeLog logs a bug at ERROR.
        fault = Fault.recording_exception()
        with fault:
            nc = await connect()
            await nc.publish(subject(), b"1")
        if fault.exc is None:
            self._pokes.recovered(what)
        else:
            self._pokes.failed(what, fault.exc)
