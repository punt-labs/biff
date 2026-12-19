"""An in-process connection to the session selected at HTTP admission."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from weakref import WeakKeyDictionary

from biff.client.errors import DaemonError
from biff.client.held_reply import HeldReply
from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.subscription import Subscription
from biff.mcp.channel_receipts import ChannelReceipts
from biff.wire.frame_reply import ErrorCode

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.session_hold import SessionLife
    from biff.wire.frames import Event


_RUNS: WeakKeyDictionary[DaemonCore, dict[SessionLife, tuple[str, ChannelReceipts]]] = (
    WeakKeyDictionary()
)


def _receipts(core: DaemonCore, life: SessionLife, run: str) -> ChannelReceipts:
    """One cursor per retained session; avoid evicting a live dormant run.

    The weak key releases the table when the daemon stops. Prune forgotten
    sessions in batches without keeping their relay or context alive.
    """
    runs = _RUNS.setdefault(core, {})
    current = runs.get(life)
    if current is not None and current[0] == run:
        return current[1]
    if current is None and len(runs) >= 64:
        live = {session.life for session in core.sessions.snapshot().values()}
        for expired in runs.keys() - live:
            del runs[expired]
    receipts = ChannelReceipts()
    runs[life] = (run, receipts)
    return receipts


@dataclass(frozen=True, slots=True)
class LocalConnection:
    """A tool or subscription sharing its transport's single attachment."""

    core: DaemonCore
    attachment: Attachment
    ended: asyncio.Event
    events: asyncio.Queue[Event] = field(default_factory=lambda: asyncio.Queue(64))
    tasks: set[asyncio.Task[None]] = field(default_factory=set[asyncio.Task[None]])

    @property
    def receipts(self) -> ChannelReceipts:
        """Share the channel cursor with reads on this run's other transports."""
        session = self.attachment.session
        if (
            self.ended.is_set()
            or not self.attachment.is_current
            or session.life.is_ended
        ):
            raise DaemonError(ErrorCode.SESSION_REPLACED, "session ended or replaced")
        return _receipts(self.core, session.life, session.run)

    async def request(self, method: str, **params: JsonValue) -> JsonValue:
        """Run a command whose reply needs no delayed confirmation."""
        held = await self.request_held(method, **params)
        await held.confirm()
        return held.result

    async def request_held(self, method: str, **params: JsonValue) -> HeldReply:
        """Use the same command dispatch and mail acknowledgement as the wire."""
        receipts = self.receipts
        number = receipts.match(method)
        try:
            async with asyncio.timeout(self.core.request_timeout):
                result = await self.core.methods.call(
                    self.attachment.session, method, params
                )
        except RefusalError as exc:
            error = exc.reply_error
            raise DaemonError(error.code, error.message) from exc
        except (TimeoutError, *RELAY_ERRORS) as exc:
            raise DaemonError(ErrorCode.INTERNAL, f"{method} failed: {exc}") from exc
        if method == "mesg":
            receipts.wake()
        if (
            number is None
            or not isinstance(result.result, dict)
            or result.result.get("error") is not False
            or (method == "wall" and (params.get("message") or params.get("clear")))
        ):
            return HeldReply(result.result, result.acknowledge)

        async def confirm() -> None:
            if result.acknowledge is not None:
                await result.acknowledge()
            if not self.ended.is_set() and self.attachment.is_current:
                receipts.confirm(number)

        return HeldReply(result.result, confirm)

    async def subscribe(self) -> None:
        """Feed this connection's channel from the daemon's arrival subscription."""
        if self.ended.is_set() or not self.attachment.is_current:
            raise DaemonError(ErrorCode.SESSION_REPLACED, "session ended or replaced")
        subscription = Subscription(
            self.attachment.session,
            self.events.put,
            self.core.seq,
            self.core.poll_interval,
        )
        task = asyncio.create_task(subscription.run())
        if not self.attachment.hold_subscription(task):
            task.cancel()
            msg = "already subscribed"
            raise ConnectionError(msg)
        self.tasks.add(task)

    async def next_event(self) -> Event:
        """Wake on an arrival or a subscription failure."""
        event = asyncio.create_task(self.events.get())
        try:
            await asyncio.wait(
                [event, *self.tasks], return_when=asyncio.FIRST_COMPLETED
            )
            if event.done():
                return event.result()
            msg = "arrival subscription ended"
            raise ConnectionError(msg)
        finally:
            event.cancel()

    async def close(self) -> None:
        """Stop any subscription. The transport owns the attachment."""
        if self.tasks:
            self.attachment.release_subscription()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
