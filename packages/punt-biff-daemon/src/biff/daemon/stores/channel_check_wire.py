"""How a channel check reaches the relay: the NATS client it uses (DES-087).

The request and reply values are in :mod:`biff.daemon.domain.channel_check_messages`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol, Self

from biff.daemon.domain.channel_check_messages import CheckAck

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from nats.aio.msg import Msg
    from nats.aio.subscription import Subscription


class CheckPort(Protocol):
    """The part of a NATS client the check uses, typed so no call is unknown.

    The client's own ``subscribe`` carries an unparameterised ``Future`` that
    type checkers report as partially unknown at every call site.
    """

    def new_inbox(self) -> str:
        """Return a fresh inbox subject."""
        ...

    async def subscribe(
        self,
        subject: str,
        queue: str = "",
        cb: Callable[[Msg], Awaitable[None]] | None = None,
    ) -> Subscription:
        """Subscribe to *subject*, calling *cb* for each message if given."""
        ...

    async def flush(self) -> None:
        """Wait until the server has processed everything sent so far."""
        ...

    async def publish(self, subject: str, payload: bytes) -> None:
        """Publish *payload* to *subject*."""
        ...


class CheckWire:
    """Publish and subscribe the check's messages on one NATS client."""

    _nc: CheckPort

    def __new__(cls, nc: CheckPort) -> Self:
        """Use *nc* for every message."""
        self = super().__new__(cls)
        self._nc = nc
        return self

    async def listen(
        self, subject: str, cb: Callable[[Msg], Awaitable[None]]
    ) -> Subscription:
        """Subscribe to *subject*, calling *cb* for each message."""
        return await self._nc.subscribe(subject, cb=cb)

    async def refuse(self, reply: str, payload: bytes) -> None:
        """Publish a refusal's *payload* to the doctor's *reply* subject."""
        await self._nc.publish(reply, payload)

    async def acknowledge(self, reply: str, session_key: str, token: str) -> None:
        """Publish *session_key*'s acknowledgement of *token* to *reply*."""
        await self._nc.publish(reply, CheckAck(session_key, token).to_payload())
