"""Authenticated, content-free arrival notices for the events WebSocket."""

from __future__ import annotations

import asyncio
import hmac
import re
import time
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from itertools import count
from typing import TYPE_CHECKING, Literal, cast, final

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.websockets import WebSocketDisconnect

from biff.daemon.domain.refusal import HandshakeRefusedError
from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.events.delivery import Delivery
from biff.daemon.operations.arrivals_reading import ArrivalsReading
from biff.daemon.operations.handshake import ServerHandshake
from biff.daemon.operations.subscription import Subscription
from biff.daemon.operations.wire import POLICY_VIOLATION
from biff.wire.frame_base import MAX_FRAME_BYTES
from biff.wire.frame_client import Hello
from biff.wire.frame_reply import Reply
from biff.wire.frames import Frames

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.websockets import WebSocket

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore as Core
    from biff.daemon.operations.wire import Wire
    from biff.wire.frame_proof import Proof
    from biff.wire.frames import Event, EventKind

__all__ = ["EventRouter"]


class _Ack(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    type: Literal["ack"]
    seq: int = Field(ge=0)


@final
@dataclass(slots=True)
class _EventWire:
    """Keep the success reply until the caller owns the attachment's cleanup."""

    _socket: WebSocket
    _reply: Reply | None = None
    _client: str = ""
    _expect_hello: bool = False

    def valid_client(self) -> bool:
        """Reject browser origins and ambiguous or oversized client identifiers."""
        ids = self._socket.headers.getlist("x-biff-client-id")
        if "origin" in self._socket.headers or len(ids) > 1:
            return False
        return not ids or re.fullmatch(r"[A-Za-z0-9_-]{1,64}", ids[0]) is not None

    def authorized(
        self, token: str, redeem: Callable[[list[str]], bool] | None
    ) -> bool:
        """Require a single bearer credential."""
        headers = self._socket.headers.getlist("authorization")
        if redeem is not None:
            return redeem(headers)
        if not token or len(headers) != 1:
            return False
        return hmac.compare_digest(headers[0].encode(), f"Bearer {token}".encode())

    @property
    def client(self) -> str:
        """Scope the optional stable instance name to the authenticated client type."""
        return self._client + ":" + self._socket.headers.get("x-biff-client-id", "")

    async def authenticate(self, core: Core, token: str) -> Attachment:
        """Bind the usual hello before starting the feed."""
        await self._socket.accept()
        # ServerHandshake names the concrete websockets Wire but only uses
        # its receive/send pair. Starlette supplies those via this adapter.
        attachment, _ = await ServerHandshake(token, core).authenticate(
            cast("Wire", self)
        )
        return attachment

    async def welcome(self) -> None:
        """Send the hello reply once the attachment has a cleanup handler."""
        if self._reply is None:
            # Reserve a borrowed attachment's subscription before the first
            # await: closing /session during the upgrade must cancel it too.
            await self._socket.accept()
            return
        await self._socket.send_text(Frames.encode(self._reply))

    async def receive(self) -> str:
        """Read one bounded text frame."""
        message = await self._socket.receive()
        if message["type"] == "websocket.disconnect":
            raise WebSocketDisconnect(message["code"])
        text = message.get("text")
        if not isinstance(text, str) or len(text.encode()) > MAX_FRAME_BYTES:
            msg = "expected a text frame"
            raise HandshakeRefusedError(msg)
        if self._expect_hello:
            self._expect_hello = False
            try:
                self._client = Hello.model_validate_json(text).client
            except ValidationError:
                # ServerHandshake owns malformed and wrong-version refusals.
                self._client = ""
        return text

    async def send(self, frame: Proof | Reply | Event) -> bool:
        """Send proofs and refusals immediately."""
        if isinstance(frame, Reply) and frame.error is None:
            self._reply = frame
        else:
            self._expect_hello = not isinstance(frame, Reply)
            await self._socket.send_text(Frames.encode(frame))
        return True

    async def snapshot(self, unread: int) -> None:
        """Allow only an integer count through from the initial summary."""
        await self._socket.send_json({"type": "snapshot", "count": unread})

    async def notice(self, seq: int, kind: EventKind) -> None:
        """Exclude all data, including wall text, talk senders and check tokens."""
        await self._socket.send_json({"type": "notice", "seq": seq, "kind": kind})


@final
@dataclass(slots=True)
class _Notices:
    """Serialize the polling, talk and check feeds with one outstanding notice."""

    _wire: _EventWire
    _core: Core
    _reading: ArrivalsReading
    _delivery: Delivery
    _clock: Callable[[], float]
    _ready: asyncio.Event = field(default_factory=asyncio.Event)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    _wake: asyncio.Event = field(default_factory=asyncio.Event)
    _space: asyncio.Event = field(default_factory=asyncio.Event)

    async def _deliver(self) -> None:
        """Check both gates on each attempt, including after reconnect."""
        await self._ready.wait()
        while True:
            self._wake.clear()
            kind = self._delivery.pending
            if kind is None:
                await self._wake.wait()
                continue
            if self._delivery.allowed(kind, self._clock()):
                await self._attempt(kind)
            try:
                await asyncio.wait_for(self._wake.wait(), self._core.poll_interval)
            except TimeoutError:
                continue

    async def _attempt(self, kind: EventKind) -> None:
        try:
            facts = await self._reading.standing().facts()
        except RELAY_ERRORS:
            return
        if facts["mesg"] and self._delivery.pending == kind:
            number = self._delivery.record(kind, self._clock())
            await self._wire.notice(number, kind)

    async def _mark(self) -> int:
        """Retry a lost relay read at the same pace as the subscription."""
        while True:
            try:
                return await self._reading.mark()
            except RELAY_ERRORS:
                await asyncio.sleep(self._core.poll_interval)

    async def _start(self, event: Event) -> None:
        unread = event.data.get("count") if isinstance(event.data, dict) else None
        if type(unread) is not int:
            msg = "invalid unread summary"
            raise ValueError(msg)
        self._delivery.reconcile(await self._mark(), unread)
        await self._wire.snapshot(unread)
        self._ready.set()

    async def _observe(self, event: Event) -> None:
        match event.kind, event.data:
            case "mail", {"mark": int(mark), "count": int(unread)}:
                self._delivery.reconcile(mark, unread)
                return
            case "wall", {"posted_at": str(posted)}:
                if not self._delivery.new_wall(posted):
                    return
            case "unread", {"count": int(unread)}:
                self._delivery.inbox(await self._mark(), unread)
            case _:
                pass
        self._delivery.change(event.kind)

    async def emit(self, event: Event) -> None:
        """Project only the initial count and subsequent event kinds."""
        if not self._ready.is_set():
            if event.kind == "unread":
                await self._start(event)
                return
            # The poll retries its baseline through an outage. Waiting for
            # the snapshot in that same task would prevent recovery.
            if event.kind in ("degraded", "recovered"):
                return
            await self._ready.wait()
        async with self._lock:
            while self._delivery.full:
                self._space.clear()
                await self._space.wait()
            await self._observe(event)
            self._wake.set()

    async def listen(self) -> int | None:
        """Observe disconnects even when no arrivals are pending."""
        while True:
            try:
                ack = _Ack.model_validate_json(await self._wire.receive())
            except WebSocketDisconnect:
                return None
            except (ValidationError, HandshakeRefusedError):
                return 1002
            if self._delivery.acknowledge(ack.seq):
                self._wake.set()
                self._space.set()

    async def run(self, attachment: Attachment) -> int | None:
        """Stop both tasks on disconnect, replacement or session end."""
        if not attachment.is_current or attachment.session.life.is_ended:
            return POLICY_VIOLATION
        welcomed = asyncio.Event()

        async def send() -> None:
            await welcomed.wait()
            async with asyncio.TaskGroup() as tasks:
                tasks.create_task(self._deliver())
                await Subscription(
                    attachment.session, self.emit, count(1), self._core.poll_interval
                ).run()

        async with asyncio.TaskGroup() as group:
            sender = group.create_task(send())
            if not attachment.hold_subscription(sender):
                sender.cancel()
                return POLICY_VIOLATION
            try:
                await self._wire.welcome()
                welcomed.set()
                reader = group.create_task(self.listen())
                done, _ = await asyncio.wait(
                    (sender, reader), return_when=asyncio.FIRST_COMPLETED
                )
                reader.cancel()
            finally:
                # Only the successful holder may cancel the sender and free
                # the slot. The borrowed attachment belongs to /session.
                attachment.release_subscription()
        return reader.result() if reader in done else POLICY_VIOLATION


@asynccontextmanager
async def _attached(
    wire: _EventWire, core: Core, token: str, bound: Attachment | None
) -> AsyncGenerator[Attachment]:
    if bound is not None:
        yield bound
    else:
        attachment = await wire.authenticate(core, token)
        try:
            yield attachment
        finally:
            core.sessions.release(attachment)


@dataclass(slots=True)
class _Entry:
    delivery: Delivery = field(default_factory=Delivery)
    idle_since: float | None = None


@final
class EventRouter:
    """Own a bounded set of delivery cursors for one listener's lifetime."""

    __slots__ = ("_capacity", "_clock", "_entries", "_redeem")

    _capacity: int
    _redeem: Callable[[list[str]], bool] | None
    _clock: Callable[[], float]
    _entries: dict[tuple[object, str, str], _Entry]

    def __new__(
        cls,
        *,
        clock: Callable[[], float] = time.monotonic,
        capacity: int = 1024,
        redeem: Callable[[list[str]], bool] | None = None,
    ) -> EventRouter:
        """Keep idle cursors for one hour, longer than the entire rate window."""
        self = super().__new__(cls)
        self._clock = clock
        self._capacity = capacity
        self._redeem = redeem
        self._entries = {}
        return self

    def _expire_idle(self) -> None:
        now = self._clock()
        for old, entry in tuple(self._entries.items()):
            if entry.idle_since is not None and entry.idle_since + 3600 <= now:
                del self._entries[old]

    def _open(self, key: tuple[object, str, str]) -> _Entry | None:
        self._expire_idle()
        if key in self._entries:
            entry = self._entries[key]
            if entry.idle_since is None:
                return None
            entry.idle_since = None
            return entry
        if len(self._entries) >= self._capacity:
            return None
        self._entries[key] = entry = _Entry()
        return entry

    async def _bound(
        self, wire: _EventWire, core: Core, attachment: Attachment
    ) -> int | None:
        session = attachment.session
        # SessionLife identifies the session incarnation without retaining
        # its relay, attachment, credentials or message content.
        key = session.life, session.run, wire.client
        entry = self._open(key)
        if entry is None:
            return 1013
        try:
            notices = _Notices(
                wire, core, ArrivalsReading(session), entry.delivery, self._clock
            )
            return await notices.run(attachment)
        finally:
            if entry.delivery.initialized:
                entry.idle_since = self._clock()
            else:
                # A refused duplicate has no obligations or rate budget.
                del self._entries[key]

    async def serve(
        self,
        socket: WebSocket,
        core: Core,
        token: str,
        *,
        bound: Attachment | None = None,
    ) -> None:
        """Check the bearer before upgrade, then authenticate and bind the hello."""
        wire = _EventWire(socket)
        if not wire.valid_client() or (
            bound is None and not wire.authorized(token, self._redeem)
        ):
            await socket.close(POLICY_VIOLATION)
            return
        try:
            async with _attached(wire, core, token, bound) as attachment:
                code = await self._bound(wire, core, attachment)
            if code is not None:
                await socket.close(code)
        except* HandshakeRefusedError:
            await socket.close(POLICY_VIOLATION)
        except* WebSocketDisconnect:
            pass
