"""The legacy ``tools/list_changed`` notification debt, kept under one lock."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, ClassVar, Self, cast

from mcp.types import ToolListChangedNotification
from mcp.types.version import MODERN_PROTOCOL_VERSIONS

from biff.server.tool_list_send import ListChanged

if TYPE_CHECKING:
    from mcp.server.session import ServerSession
    from mcp.server.subscriptions import SubscriptionBus

    from biff.server.channel import ChannelLink

logger = logging.getLogger(__name__)

_NOTIFY_SEND_TIMEOUT = 3.0
_GIVE_UP_AFTER = 3


@dataclass
class HandshakeDelivery:
    """Track legacy notification debt under one lock (DES-061)."""

    # The one delivery this process owes its client; built on first use so a test
    # can drop it with ``reset``.
    _process: ClassVar[HandshakeDelivery | None] = None

    _session: ServerSession | None = None
    _pending_notify: bool = False
    # Channel mode serves one connection for the process's life: a failed send
    # keeps its session, and a write the SDK dropped stays owed (DES-087).
    _link: ChannelLink | None = None
    # Sends that failed in a row: a retry that keeps timing out is given up.
    _misses: int = 0
    # Hold across send and debt update so a concurrent success cannot erase a drop.
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @classmethod
    def for_process(cls) -> Self:
        """Return the delivery this process owes, creating it on first use."""
        if cls._process is None:
            cls._process = cls()
        return cast("Self", cls._process)

    @classmethod
    def reset(cls) -> None:
        """Forget the process's delivery and its debt, for test isolation."""
        cls._process = None

    async def capture_session(self, session: ServerSession) -> None:
        """Capture the handshake session and flush any notification owed."""
        if session.protocol_version in MODERN_PROTOCOL_VERSIONS:
            return
        async with self._lock:
            self._session = session
            if self._pending_notify:
                await self._notify_standalone()

    async def notify(self, bus: SubscriptionBus | None = None) -> None:
        """Publish to modern subscribers and notify the handshake client.

        Args:
            bus: Server event bus, or None to send the handshake notification only.
        """
        from fastmcp.server.dependencies import get_context  # noqa: PLC0415

        try:
            ctx = get_context()
        except RuntimeError:
            ctx = None
        legacy = (
            ctx is None or ctx.session.protocol_version not in MODERN_PROTOCOL_VERSIONS
        )
        # Owe the change before the first await: a cancellation at the bus
        # checkpoint must not leave a changed description with no debt.
        self._pending_notify = self._pending_notify or legacy
        if bus is not None:
            await ListChanged(_NOTIFY_SEND_TIMEOUT, None).publish(bus)

        if ctx is None:
            async with self._lock:
                await self._notify_standalone()
        elif legacy:
            async with self._lock:
                sent = await ListChanged(_NOTIFY_SEND_TIMEOUT, self._link).send(
                    lambda: ctx.send_notification(ToolListChangedNotification())
                )
                self._count(delivered=sent.delivered)
                self._session = ctx.session

    async def flush_owed(self) -> None:
        """Retry a notification a single connection still owes (DES-087)."""
        async with self._lock:
            if (
                self._link
                and self._pending_notify
                and not self._link.seconds_until_ready()
            ):
                await self._notify_standalone()

    def seconds_until_retry(self) -> float | None:
        """Seconds until an owed notification becomes sendable; ``None`` if none is.

        The daemon descriptions arm one one-shot retry for that moment: the end of
        the link's back-off or, with no session captured, of the handshake
        window, whichever is later.  A debt that is sendable now has nothing to
        wait for, and nothing is armed when nothing is owed.
        """
        link = self._link
        if not (link and self._pending_notify and link.is_open):
            return None  # nothing owed, or the connection is gone
        if self._misses >= _GIVE_UP_AFTER:
            return None  # left for the next arrival, tool call or initialize
        wait = link.seconds_until_ready()
        if self._session is not None:
            return wait
        # Nothing can be sent before ``initialize``; after the window it only
        # arrives with ``initialize``, which flushes.
        return max(wait, link.window_remaining()) if link.window_remaining() else None

    def _count(self, *, delivered: bool) -> None:
        """Record a send's outcome; say once that the retry gave up."""
        self._pending_notify = not delivered
        if delivered or self._session is not None:  # no session: nothing was tried
            self._misses = 0 if delivered else self._misses + 1
        if self._misses == _GIVE_UP_AFTER and not delivered:
            logger.info(
                "Tool list notification: gave up retrying after %d failed sends;"
                " it is sent with the next event",
                self._misses,
            )

    def serve_single_connection(self, link: ChannelLink) -> None:
        """Serve one connection for the process's life, observed through *link*.

        The connection starts with no stored session; ``initialize`` captures it.
        """
        self._session, self._link = None, link

    async def _notify_standalone(self) -> None:
        self._pending_notify = True
        push = self._session.send_tool_list_changed if self._session else None
        sent = await ListChanged(_NOTIFY_SEND_TIMEOUT, self._link).send(push)
        self._count(delivered=sent.delivered)
        self._session = self._session if sent.keep_session else None
