"""An in-memory stand-in for the NATS core publish/subscribe talk rides on."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.relay import LocalRelay

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from biff.daemon.operations.talk_feed import TalkClient
    from biff.wire.models import UserSession


@dataclass(frozen=True)
class BusMessage:
    """What a subscriber's callback receives."""

    data: bytes


type Callback = Callable[[BusMessage], Awaitable[None]]


@final
class BusSubscription:
    """The handle ``subscribe`` returns."""

    def __init__(self, bus: TalkBus, subject: str, callback: Callback) -> None:
        self._bus = bus
        self._subject = subject
        self._callback = callback

    async def unsubscribe(self) -> None:
        self._bus.drop(self._subject, self._callback)


@final
class TalkBus:
    """Core NATS in miniature: a subject reaches every current subscriber once."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[Callback]] = {}
        self.published: list[tuple[str, bytes]] = []
        self.subscribed: Counter[str] = Counter()  # per subject
        self.broken = False
        self.refused_types: set[str] = set()  # frame types publish refuses
        self.refusals = 0  # publishes refused so far
        self.subscribe_delay = 0.0
        self.subscribe_block: asyncio.Event | None = None
        self.flush_gate: asyncio.Event | None = None
        self.flush_fails = False
        self.failed_flushes: Counter[str] = Counter()  # per subject
        self._queued: list[tuple[str, Callback]] = []
        self.relays: list[TalkBusRelay] = []

    async def publish(self, subject: str, payload: bytes) -> None:
        if self.broken or (
            self.refused_types and json.loads(payload)["type"] in self.refused_types
        ):
            self.refusals += 1
            msg = "the relay is wedged"
            raise TimeoutError(msg)
        self.published.append((subject, payload))
        for callback in list(self._subscribers.get(subject, [])):
            await callback(BusMessage(payload))

    async def subscribe(self, subject: str, cb: Callback) -> BusSubscription:
        await asyncio.sleep(self.subscribe_delay)
        if self.subscribe_block is not None:
            await self.subscribe_block.wait()
        self.subscribed[subject] += 1
        # As with NATS, the server acts on the subscription only once the client
        # has flushed it: until then a frame for the subject is lost.
        self._queued.append((subject, cb))
        return BusSubscription(self, subject, cb)

    async def flush(self) -> None:
        if self.flush_fails:
            for subject, _ in self._queued:  # each feed's own subscription
                self.failed_flushes[subject] += 1
            msg = "the flush timed out"
            raise TimeoutError(msg)
        if self.flush_gate is not None:
            await self.flush_gate.wait()
        queued, self._queued = self._queued, []
        for subject, cb in queued:
            self._subscribers.setdefault(subject, []).append(cb)

    def drop(self, subject: str, callback: Callback) -> None:
        if (subject, callback) in self._queued:
            self._queued.remove((subject, callback))
        else:
            self._subscribers[subject].remove(callback)

    def total_subscribers(self) -> int:
        return sum(len(callbacks) for callbacks in self._subscribers.values())

    def subscribes_to(self, subject: str) -> int:
        """Return how many subscriptions to *subject* were ever requested.

        Counted per subject on purpose: every session on the relay resubscribes when
        its generation rises, so a total would rise for a neighbour's subscription
        while this subject still holds its old one.
        """
        return self.subscribed[subject]

    def subscriber_count(self, subject: str) -> int:
        return len(self._subscribers.get(subject, []))


class TalkBusRelay(LocalRelay):
    """A local relay whose talk frames travel over a shared :class:`TalkBus`."""

    _bus: TalkBus
    generation: int
    down: bool
    stale: bool
    failed_dials: Counter[str]  # per session key
    crash: Exception | None
    dial_fails: bool
    failed_acquisitions: Counter[str]  # per session key

    def __new__(cls, data_dir: Path, bus: TalkBus) -> Self:
        self = super().__new__(cls, data_dir)
        self._bus = bus
        self.generation = 1
        self.down = False
        self.stale = False
        self.failed_dials = Counter()
        self.crash = None
        self.dial_fails = False
        self.failed_acquisitions = Counter()
        bus.relays.append(self)
        return self

    @property
    def connection_generation(self) -> int:
        return self.generation

    def talk_notify_subject(self, session_key: str) -> str:
        # The feed asks for its subject right after it dials, so this is where
        # an outage is felt by one session's feed and counted for that session.
        if self.crash is not None:
            self.failed_dials[session_key] += 1
            raise self.crash
        if self.down:
            self.failed_dials[session_key] += 1
            msg = "no connection"
            raise TimeoutError(msg)
        return f"talk.notify.{session_key}"

    async def get_nc(self) -> TalkClient:
        if self.dial_fails:  # acquiring the connection itself fails
            # The caller is a feed task named "talk <session key>"; counting by
            # that name keeps one feed's failures from standing for another's.
            task = asyncio.current_task()
            name = task.get_name() if task is not None else ""
            self.failed_acquisitions[name.removeprefix("talk ")] += 1
            msg = "cannot acquire a connection"
            raise TimeoutError(msg)
        return self._bus

    async def get_session(self, session_key: str) -> UserSession | None:
        self._check_presence()
        return await super().get_session(session_key)

    async def update_session(self, session: UserSession) -> None:
        self._check_presence()
        await super().update_session(session)

    def _check_presence(self) -> None:
        if self.stale:
            msg = "presence is unreachable"
            raise TimeoutError(msg)
