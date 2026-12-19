"""Send Claude Code channel events when mail, walls and talk arrive (DES-087).

The emitter is driven by arrivals: ``DaemonChannelFeed`` calls
:meth:`ChannelEmitter.check` on a pass that a relay push, a wake poke, a tool
call or a deadline caused.  It never runs on a cadence.  The one timer it may
arm is a one-shot that sends an event the rate limit held back, armed only
while one is held.

``docs/specs/notification.tex`` (Channel Delivery) models it: ``chanNewer`` is "the
current state is newer than the last-sent record", ``chanHeld`` is "held by the
rate limit", ``chanRetried`` and ``chanDormant`` are the two-attempt cycle after
a timed-out send.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self, final

from biff.mcp.channel_check import ChannelCheck
from biff.mcp.channel_content import EventKind
from biff.mcp.channel_gate import Gate, ReadinessGate
from biff.mcp.channel_rate import RateLimit, RateWindow
from biff.mcp.channel_reading import ArrivalReader, EventSink, Reading
from biff.mcp.channel_timer import OneShotTimer
from biff.mcp.channel_unavailable import ChannelUnavailableError
from biff.wire.failure_log import TRANSPORT_ERRORS, EpisodeLog

if TYPE_CHECKING:
    from biff.mcp.arrivals_snapshot import ArrivalsSnapshot
    from biff.mcp.channel_receipts import ChannelReceipts

logger = logging.getLogger(__name__)

RETRY_SECONDS = 1.0
"""How long after a timed-out send the deferred send tries that kind again."""

MAX_READ_RETRIES = 3
"""Failed reads of one kind in a row before the deferred retry gives up."""


class RetriesExhaustedError(TimeoutError):
    """The relay did not answer within the deferred retries."""


@final
class _HeldKinds:
    """The kinds held for a later try, each with the time it is due.

    It lives here, not in its own module: the layer table classes a new
    ``server`` module as the outermost ring, which this ring may not import.
    """

    _clock: Callable[[], float]
    _give_up: Callable[[EventKind, RetriesExhaustedError], None]
    _due: dict[EventKind, float]
    _retried: set[EventKind]
    _misses: dict[EventKind, int]
    _dormant: dict[EventKind, Hashable]

    def __new__(
        cls,
        clock: Callable[[], float],
        give_up: Callable[[EventKind, RetriesExhaustedError], None],
    ) -> Self:
        """Create an empty set of held kinds that reads time from *clock*.

        *give_up* is told when a kind's failed reads reach the cap, so the owner
        decides how that is reported.
        """
        self = super().__new__(cls)
        self._clock = clock
        self._give_up = give_up
        self._due = {}
        self._retried = set()
        self._misses = {}
        self._dormant = {}
        return self

    def __contains__(self, kind: object) -> bool:
        """Whether *kind* is held."""
        return kind in self._due

    @property
    def kinds(self) -> frozenset[EventKind]:
        """The kinds held now."""
        return frozenset(self._due)

    @property
    def is_empty(self) -> bool:
        """Whether nothing is held."""
        return not self._due

    def hold_for(self, kind: EventKind, seconds: float) -> None:
        """Hold *kind* until *seconds* from now."""
        self._due[kind] = self._clock() + seconds

    def due(self, now: float) -> list[EventKind]:
        """Return the held kinds whose time has come by *now*."""
        return [kind for kind, due in self._due.items() if due <= now]

    def next_delay(self) -> float:
        """Seconds until the earliest held kind is due, never negative.

        Raises:
            ValueError: Nothing is held.
        """
        return max(min(self._due.values()) - self._clock(), 0.0)

    def release(self, kind: EventKind) -> None:
        """Stop holding *kind* and forget its retries; its record is unchanged."""
        self._due.pop(kind, None)
        self._retried.discard(kind)
        self._misses.pop(kind, None)

    def read_succeeded(self, kind: EventKind) -> None:
        """Forget the failed reads of *kind*: the relay answered."""
        self._misses.pop(kind, None)

    def read_failed(self, kind: EventKind) -> None:
        """Hold *kind* for one more try after a failed read; then give up.

        The cap keeps a persistent failure from becoming a cadence; the next
        arrival, tool call or reconnect tries again.
        """
        misses = self._misses.get(kind, 0) + 1
        if misses > MAX_READ_RETRIES:
            self.release(kind)  # forgets the misses: the next episode starts afresh
            self._give_up(
                kind,
                RetriesExhaustedError(f"gave up after {MAX_READ_RETRIES} failed reads"),
            )
            return
        self._misses[kind] = misses
        self.hold_for(kind, RETRY_SECONDS)

    def send_timed_out(self, kind: EventKind, fingerprint: Hashable) -> None:
        """Hold *kind* for one more try; a second timeout puts it to sleep."""
        if kind in self._retried:
            self.release(kind)
            self._dormant[kind] = fingerprint
        else:
            self._retried.add(kind)
            self.hold_for(kind, RETRY_SECONDS)

    def is_asleep(self, kind: EventKind, fingerprint: Hashable, *, frees: bool) -> bool:
        """Whether *kind* timed out twice and nothing has woken it.

        *frees* is set when a reconnect or tool call frees sleeping kinds, and a
        changed *fingerprint* wakes the kind too.
        """
        if frees or self._dormant.get(kind, fingerprint) != fingerprint:
            self._dormant.pop(kind, None)
        return kind in self._dormant

    def forget_schedule(self) -> None:
        """Drop what is held and retried; the connection ended."""
        self._due.clear()
        self._retried.clear()

    def clear(self) -> None:
        """Forget everything: the session this serves has changed."""
        self.forget_schedule()
        self._misses.clear()
        self._dormant.clear()


class ChannelEmitter:
    """Turn arrivals into rate-limited ``notifications/claude/channel`` events.

    With no link (channel mode off) it does nothing and reads nothing.  An event
    goes out only when the client has sent ``notifications/initialized``, mesg is
    on, and the kind's rate window is open; otherwise the kind stays owed with
    its record unchanged and goes out later with current values.
    """

    @dataclass(frozen=True, slots=True)
    class Tuning:
        """What tests replace: the rate limit, the clock and the channel check."""

        limit: RateLimit | None = None  # None: the design's constants
        clock: Callable[[], float] = time.monotonic
        check: ChannelCheck | None = None  # None: one of the emitter's own

    _arrivals: ArrivalReader
    _wake: Callable[[], None]
    _link: EventSink | None
    _clock: Callable[[], float]
    _rate: RateWindow
    _check: ChannelCheck
    _log: EpisodeLog
    _lock: asyncio.Lock
    _gate: ReadinessGate
    _held: _HeldKinds
    _frees_dormant: bool
    _timer: OneShotTimer

    def __new__(
        cls,
        wake: Callable[[], None],
        *,
        arrivals: ArrivalReader,
        gate: ReadinessGate,
        tuning: Tuning = Tuning(),
    ) -> Self:
        """Create a dormant emitter; :meth:`serve` gives it a link.

        Args:
            wake: Ask the feed for a pass; called when a gate opens.
            arrivals: What has arrived, as biffd reports it.
            gate: When an event may go out.
            tuning: The rate limit, clock and channel check; defaults for production.
        """
        limit, clock, check = tuning.limit, tuning.clock, tuning.check
        self = super().__new__(cls)
        self._arrivals = arrivals
        self._wake = wake
        self._link = None
        self._clock = clock
        self._rate = RateWindow(limit or RateLimit(), clock)
        self._check = check or ChannelCheck(clock)
        self._log = EpisodeLog(logger, TRANSPORT_ERRORS)
        self._lock = asyncio.Lock()
        self._gate = gate
        self._held = _HeldKinds(
            clock,
            lambda kind, exc: self._log.failed(f"channel retry ({kind.value})", exc),
        )
        self._frees_dormant = False
        self._timer = OneShotTimer(
            self.deferred_send,
            lambda exc: self._log.failed("channel deferred send", exc),
        )
        return self

    # -- Gates ---------------------------------------------------------------

    @property
    def is_enabled(self) -> bool:
        """Whether channel mode is on."""
        return self._link is not None

    def is_timer_armed(self) -> bool:
        """Whether the one-shot deferred send is armed."""
        return self._timer.armed

    @property
    def held(self) -> frozenset[EventKind]:
        """The kinds the rate limit is holding back."""
        return self._held.kinds

    def serve(self, link: EventSink) -> None:
        """Turn channel mode on for the connection *link* carries.

        Mail that arrived while biffd was unreachable is announced when the
        feed's subscription rebinds, which calls :meth:`reconnected`.
        """
        self._link = link

    async def notice(self, text: str) -> bool:
        """Send *text* as one event of kind ``notice``; say whether the client took it.

        Not an arrival: no rate limit and no record apply.  It tells the model
        something about the channel itself, such as that it is not live.  ``False``
        means the connection is not open or the send failed, so the caller may try
        again.
        """
        link = self._link
        if link is None or not link.is_open:
            return False
        try:
            await link.send(text, {"kind": "notice"})
        except (TimeoutError, ChannelUnavailableError) as exc:
            # A notice is sent from inside the handler of biffd's refusal, so a
            # traceback would print biffd's words through the failure's context:
            # the failure is said by its type and text instead.
            logger.warning(
                "channel notice not sent (%s: %s): %s", type(exc).__name__, exc, text
            )
            return False
        return True

    def owe_check(self, token: str) -> None:
        """Owe the channel check event for *token*, which biffd made and accepted."""
        self._check.owe(token)

    def initializing(self) -> None:
        """Close the gate: the client sent ``initialize`` and is not yet ready."""
        self._gate.initializing()

    def initialized(self) -> None:
        """Open the gate: the client sent ``notifications/initialized``."""
        self._gate.initialized()
        if self.is_enabled:
            self._wake()

    def reconnected(self) -> None:
        """Wake the feed: the relay is back and may have missed an arrival.

        In channel mode the next pass also lets a kind that timed out twice try
        again.
        """
        if self.is_enabled:
            self._frees_dormant = True
        self._wake()

    def tool_called(self) -> None:
        """Ask for a pass after a tool call; a kind that timed out twice retries.

        ``/mesg`` is a tool call and the session record it writes is what the
        sender reads, so a pass after the call sends what mesg held back.
        """
        if self.is_enabled:
            self._frees_dormant = True
            self._wake()

    # -- The sender ----------------------------------------------------------

    async def check_numbered(
        self, receipts: ChannelReceipts, snapshot: ArrivalsSnapshot
    ) -> float | None:
        """Hosted MCP: an enqueue leaves the notice due until a matching read.

        The feed refreshes mesg and arrivals before each scheduled attempt.
        Doctor tokens stay outside both the receipt and the arrival budget.
        """
        async with self._lock:
            link = self._link
            if link is None or not link.is_open:
                return None
            if await self._gate.state() != Gate.OPEN:
                return None
            await self._check.send_owed(link)
            delays: list[float] = []
            for kind in EventKind:
                reading = await self._read(kind)
                if reading is None:
                    delays.append(RETRY_SECONDS)
                    continue
                delay = await self._deliver_numbered(receipts, reading, snapshot, link)
                if delay is not None:
                    delays.append(delay)
            return min(delays, default=None)

    @staticmethod
    async def _deliver_numbered(
        receipts: ChannelReceipts,
        reading: Reading,
        snapshot: ArrivalsSnapshot,
        link: EventSink,
    ) -> float | None:
        try:
            return await receipts.deliver(reading, snapshot, link)
        except (TimeoutError, ChannelUnavailableError):
            return receipts.wait

    async def check(self) -> None:
        """Announce whatever is owed; called on a feed pass an arrival caused."""
        if self._link is None:
            return  # channel mode is off
        async with self._lock:
            gate = await self._gate.state()
            if gate is Gate.OPEN:
                await self._check.send_owed(self._link)
                await self._announce()
            elif gate is Gate.UNREADABLE:
                await self._retry_owed()
            self._rearm()

    async def _announce(self) -> None:
        """Read every kind and send, hold or drop it; the gate is open."""
        frees, self._frees_dormant = self._frees_dormant, False
        for kind in EventKind:
            reading = await self._read(kind)
            if reading is None:
                self._held.read_failed(kind)
            elif not self._held.is_asleep(kind, reading.fingerprint, frees=frees):
                await self._consider(reading)

    async def _retry_owed(self) -> None:
        """Retry what is owed or held, nothing else; the gate could not be read."""
        for kind in EventKind:
            reading = await self._read(kind)
            if reading is None or reading.is_owed or kind in self._held:
                self._held.read_failed(kind)

    async def close(self) -> None:
        """Stop for good: cancel the timer, end a firing in progress, drop the link.

        The channel loop calls it when the connection ends, before the relay
        closes, so a timer can never read a relay that is going away.
        """
        await self.reset()
        self._link = None

    async def reset(self) -> None:
        """Forget what is held or owed: the session this serves has changed.

        The timer is cancelled and a firing in progress is ended and waited for,
        so a send for the old session cannot record itself against the new one.
        """
        await self._timer.stop()
        self._held.clear()

    async def deferred_send(self) -> None:
        """Handle the one-shot timer: send, drop or release each kind that is due.

        For each held kind whose time has come: send it; drop it when nothing is
        owed any more; release it, record unchanged, when mesg is off or the
        client is not initialised; or, when the send times out, hold it for one
        more try.  It never wakes a kind that went dormant.
        """
        async with self._lock:
            if self._link is None or not self._link.is_open:
                self._held.forget_schedule()  # the connection ended
                return
            gate = await self._gate.state()
            now = self._clock()
            for kind in self._held.due(now):
                reading = await self._read(kind) if gate is Gate.OPEN else None
                if gate is Gate.CLOSED:
                    logger.info("channel event (%s) released, still owed", kind.value)
                    self._held.release(kind)  # mesg off or not initialised: stays owed
                elif reading is None:
                    self._held.read_failed(kind)
                else:
                    await self._consider(reading)
            self._rearm()

    async def _consider(self, reading: Reading) -> None:
        """Send, hold or drop one kind according to the rate window."""
        if not reading.is_owed:
            if reading.is_newer:
                reading.commit()  # nothing is owed: read, expired or withdrawn
            self._held.release(reading.kind)
            return
        wait = self._rate.opens_in(reading.kind)
        if wait > 0:
            if reading.kind not in self._held:
                logger.info(
                    "channel event (%s) held %.0fs by the rate limit",
                    reading.kind.value,
                    wait,
                )
            self._held.hold_for(reading.kind, wait)
            return
        await self._send(reading)

    async def _send(self, reading: Reading) -> None:
        """Send *reading*'s event; the record advances once it is handed to the writer.

        A normal return means the frame reached the stdout writer task, not that
        the client read it.  If that write then fails the single client
        connection is dead, and the next session starts from current state.
        """
        link, event, kind = self._link, reading.event, reading.kind
        if link is None or event is None:
            return
        label = f"channel event ({kind.value})"
        try:
            await link.send(event.content, event.meta)
        except TimeoutError as exc:
            self._log.failed(label, exc)
            self._held.send_timed_out(kind, reading.fingerprint)
        except ChannelUnavailableError:
            logger.warning("%s not sent: the client connection is closed", label)
            self._held.release(kind)
        except Exception as exc:  # a bug in the sender logs at ERROR
            logger.debug("%s failed", label, exc_info=True)
            self._log.failed(label, exc)
            self._held.release(kind)
        else:
            logger.info(
                "channel event (%s) queued, count=%s; display not confirmed",
                kind.value,
                event.meta.get("count", "-"),
            )
            reading.commit()
            self._rate.record(kind)
            self._held.release(kind)
            self._log.recovered(label)

    # -- The one timer -------------------------------------------------------

    def _rearm(self) -> None:
        """Arm the deferred send for the earliest held kind; cancel it if none."""
        self._timer.cancel()
        if self._held.is_empty or self._link is None or not self._link.is_open:
            return
        self._timer.arm(self._held.next_delay())

    # -- Reading what is true now --------------------------------------------

    async def _read(self, kind: EventKind) -> Reading | None:
        """Read *kind* from the relay and talk state; ``None`` if the read failed."""
        label = f"channel read ({kind.value})"
        try:
            reading = await self._arrivals.reading(kind)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("%s failed", label, exc_info=True)
            self._log.failed(label, exc)
            return None
        self._log.recovered(label)
        self._log.recovered(f"channel retry ({kind.value})")
        self._held.read_succeeded(kind)
        return reading
