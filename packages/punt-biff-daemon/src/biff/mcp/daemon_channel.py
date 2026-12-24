"""Feed the channel emitter from biffd's subscription instead of a relay of its own."""

from __future__ import annotations

import asyncio
import logging
from contextlib import nullcontext, suppress
from contextvars import Context
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, cast, final

from biff.client.errors import DaemonError
from biff.client.nudge import DaemonNotInstalledError, DaemonPortFileError
from biff.mcp.arrivals_snapshot import ArrivalsSnapshot, SnapshotHub
from biff.mcp.channel_emitter import ChannelEmitter
from biff.mcp.channel_receipts import ReceiptSource
from biff.mcp.daemon_arrivals import DaemonArrivals, DaemonGate
from biff.wire.frame_reply import ErrorCode
from biff.wire.unloggable import UnloggableError

if TYPE_CHECKING:
    from biff.client.connection_port import DaemonConnection
    from biff.mcp.channel_check import ChannelCheck
    from biff.mcp.channel_rate import RateLimit
    from biff.mcp.mcp_link import McpLink
    from biff.wire.frames import Event
    from biff.wire.session_routing import SessionRouting

__all__ = ["DaemonChannelFeed"]

logger = logging.getLogger(__name__)

RETRY_SECONDS: Final = 1.0
"""How long after a lost subscription the feed opens it again, at first."""

MAX_RETRY_SECONDS: Final = 10.0

STABLE_SECONDS: Final = 30.0
"""How long a subscription must stay up before its loss starts the backoff afresh."""

SLOW_RETRY_SECONDS: Final = 60.0
"""How long the feed waits between tries while biffd will not serve this process."""

_REFUSALS: Final = frozenset({ErrorCode.BAD_HELLO, ErrorCode.UNSUPPORTED_VERSION})
"""What biffd answers when it will not serve this process, until that is changed."""

_UNFINDABLE: Final = (DaemonNotInstalledError, DaemonPortFileError)
"""Failures to find biffd that a quick retry cannot mend."""


@final
class DaemonChannelFeed:
    """Subscribes to biffd for one session and drives the channel emitter from it.

    It holds a connection of its own, which attaches to the session beside the
    one the tools use.  Each event of biffd (an arrival summary, never a body) is
    followed by one ``arrivals`` request, so what the emitter reads is what is
    true now, and by a pass of the emitter, which keeps its rate limit, held
    kinds and retry.  A lost connection is opened again, and biffd's summary on
    the new subscription announces the mail that came meanwhile.  A new session
    id (``/clear``, a resume) moves the feed to that session.
    """

    @dataclass(frozen=True, slots=True)
    class Pacing:
        """How soon the feed opens a lost subscription again, in seconds."""

        retry: float = RETRY_SECONDS
        stable: float = STABLE_SECONDS
        slow: float = SLOW_RETRY_SECONDS

    __slots__ = (
        "_arrivals",
        "_emitter",
        "_hub",
        "_link",
        "_logged",
        "_pass",
        "_retiring",
        "_retry",
        "_slow",
        "_stable",
        "_task",
        "_told",
        "_up_since",
        "_wait",
    )

    _link: McpLink
    _arrivals: DaemonArrivals
    _hub: SnapshotHub
    _emitter: ChannelEmitter
    _retry: float
    _slow: float
    _logged: set[str]
    _told: set[str]
    _pass: asyncio.Event
    _task: asyncio.Task[None] | None
    _retiring: set[asyncio.Task[None]]
    _wait: float
    _stable: float
    _up_since: float | None

    def __new__(
        cls,
        *,
        link: McpLink,
        check: ChannelCheck,
        limit: RateLimit | None = None,
        hub: SnapshotHub | None = None,
        pacing: Pacing = Pacing(),
    ) -> Self:
        """Feed an emitter, made here, from the subscriptions *link* opens.

        *check* is the session's channel check, which the emitter owes tokens to;
        *limit* is the emitter's rate limit, the design's by default; *pacing*
        is how soon a lost subscription is opened again.
        """
        self = super().__new__(cls)
        self._link = link
        self._arrivals = DaemonArrivals()
        self._hub = hub or SnapshotHub()
        self._emitter = ChannelEmitter(
            self.poke,
            arrivals=self._arrivals,
            gate=DaemonGate(self._arrivals),
            tuning=ChannelEmitter.Tuning(check=check, limit=limit),
        )
        self._retry = pacing.retry
        self._slow = pacing.slow
        self._logged = set()
        self._told = set()
        self._wait = pacing.retry
        self._stable = pacing.stable
        self._up_since = None
        self._pass = asyncio.Event()
        self._task = None
        self._retiring = set()
        return self

    @property
    def emitter(self) -> ChannelEmitter:
        """The emitter this feed drives; the server sends its events."""
        return self._emitter

    def poke(self) -> None:
        """Ask for a pass of the emitter: a gate opened, or a tool was called."""
        self._pass.set()

    def bind(self, routing: SessionRouting) -> None:
        """Follow the session *routing* names, leaving the one it followed.

        What was sent, seen and known of the old session is dropped once nothing
        of it is in flight: an inbox's mark orders mail within that inbox only, so
        a new session may start lower, and a send still running for the old one
        must not record its mark against the new one.
        """
        # The replacement can itself be cancelled before its first turn.
        # Retire the previous task now and retain it until cleanup finishes.
        if self._task is not None and not self._task.done():
            self._retiring.add(self._task)
            # Let an already accepted notice finish its current turn.
            asyncio.get_running_loop().call_soon(self._task.cancel)
        # A fresh context: bind runs in a request that a notification must not use.
        self._task = asyncio.create_task(
            self._move(tuple(self._retiring), routing.session_id),
            name="channel feed",
            context=Context(),
        )
        self._task.add_done_callback(self._ended)
        self._task.add_done_callback(self._retiring.discard)

    async def unbind(self) -> None:
        """Detach the channel and tool connections when activation is withdrawn."""
        await self.close()
        await self._link.close(settle_reads=True)
        await self._emitter.reset()
        self._arrivals.forget()

    async def _move(
        self, previous: tuple[asyncio.Task[None], ...], session_id: str
    ) -> None:
        """Stop the old session's feed and sends, forget it, then follow the new."""
        if previous:
            await asyncio.shield(asyncio.gather(*previous, return_exceptions=True))
        self._hub.open()  # only now: nothing of the old session is still drawing
        await self._link.release(keep=session_id)  # and its looks end with it
        # Only now: the old feed may have been inside a notice that landed after
        # bind() cleared these, and would have left its cause marked as told.
        self._logged.clear()
        self._told.clear()
        await self._emitter.reset()
        self._arrivals.forget()
        await self._follow(session_id)

    @staticmethod
    def _ended(task: asyncio.Task[None]) -> None:
        """Say what ended a feed task nobody cancelled: nothing else is watching."""
        if not task.cancelled() and (exc := task.exception()) is not None:
            logger.error(
                "the channel feed ended with %s",
                UnloggableError.loggable(exc),
                exc_info=UnloggableError.traceable(exc),
            )

    async def close(self) -> None:
        """Stop following; the connection closes with the task.

        A feed that already died has its error logged, not raised here; a
        cancellation aimed at the caller is the caller's own and propagates.  What
        the display would still draw (a timer, a pending snapshot) stops with it.
        """
        self._hub.close()
        task, self._task = self._task, None
        if task is not None:
            if not task.done():
                self._retiring.add(task)  # a concurrent unbind must wait too
                task.cancel()
            elif not task.cancelled() and (exc := task.exception()) is not None:
                logger.warning(
                    "the channel feed had ended with %s",
                    UnloggableError.loggable(exc),
                    exc_info=UnloggableError.traceable(exc),
                )
        # A cancelled replacement may have stopped waiting for its predecessor.
        await asyncio.gather(*self._retiring, return_exceptions=True)

    async def _follow(self, session_id: str) -> None:
        """Hold a subscription for *session_id*, opening it again when it is lost.

        Whatever ends a subscription, an unexpected error included, is logged and
        followed by another try: a feed that stopped quietly would leave the
        channel dead until the next ``/clear``.
        """
        self._wait = self._retry
        while True:
            try:
                await self._subscribed(session_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._will_not_serve(exc):
                    # Said once per cause, to the log and to the model; the feed
                    # keeps trying slowly, so a repair (biff daemon restart, biff
                    # install) brings the events back without a new session.
                    cause = UnloggableError.loggable(exc)
                    if cause not in self._logged:
                        self._logged.add(cause)
                        # biffd's words can name another user: log its code.
                        logger.error(
                            "biffd will not serve this session: %s; channel events "
                            "and biff tools are off until that is fixed (biff doctor)",
                            UnloggableError.loggable(exc),
                            exc_info=UnloggableError.traceable(exc),
                        )
                    # A notice the client could not take is sent again next cycle.
                    notice = (
                        f"biff: biffd will not serve this session ({cause}); "
                        "do not poll, biff tools use the same connection. "
                        "Tell the user to run `biff doctor`."
                    )
                    if cause not in self._told and await self._emitter.notice(notice):
                        self._told.add(cause)
                    await asyncio.sleep(self._slow)
                    continue
                self._backoff_after_loss()
                logger.warning(
                    "channel events from biffd stopped: %s; opening again in %.1fs",
                    UnloggableError.loggable(exc),
                    self._wait,
                    exc_info=UnloggableError.traceable(exc),
                )
                await asyncio.sleep(self._wait)
                self._wait = min(self._wait * 2, MAX_RETRY_SECONDS)

    @staticmethod
    def _leaves(failed: BaseException) -> list[Exception]:
        """Return the failures inside *failed*, however deeply groups nest them."""
        if isinstance(failed, BaseExceptionGroup):
            group = cast("BaseExceptionGroup[BaseException]", failed)
            return [
                leaf
                for member in group.exceptions
                for leaf in DaemonChannelFeed._leaves(member)
            ]
        return [cast("Exception", failed)]

    @staticmethod
    def _cause_of(failed: ExceptionGroup[Exception]) -> Exception:
        """Return the failure to report for a task group that failed.

        The first one biffd will not serve us over, else the first failure: the
        cause that decides whether the feed retries slowly or as a lost connection.
        """
        leaves = DaemonChannelFeed._leaves(failed)
        return next(
            (leaf for leaf in leaves if DaemonChannelFeed._will_not_serve(leaf)),
            leaves[0],
        )

    @staticmethod
    def _will_not_serve(exc: Exception) -> bool:
        """Return whether *exc* is biffd's refusal, or biffd cannot be found."""
        if isinstance(exc, DaemonError):
            return exc.code in _REFUSALS
        return isinstance(exc, _UNFINDABLE)

    def _backoff_after_loss(self) -> None:
        """Start the wait afresh if the lost subscription had stayed up long enough.

        One that dies at once (biffd crash-looping, or a pass that raises every
        time) must back off, not retry at the base delay for ever.
        """
        up, self._up_since = self._up_since, None
        if up is not None and asyncio.get_running_loop().time() - up >= self._stable:
            self._wait = self._retry

    async def _subscribed(self, session_id: str) -> None:
        """Run one subscription: summary, then each arrival, until it is lost."""
        client = await self._link.open(session_id)
        try:
            who = cast("dict[str, object]", await self._data(client, "status"))
            user, _, tty = str(who["session_key"]).partition(":")
            self._arrivals.is_whom(user, frozenset({tty, str(who["tty_name"])}))
            await client.subscribe()
            await self._refresh(client)
            self._emitter.reconnected()  # what came while no subscription ran
            self._up_since = asyncio.get_running_loop().time()
            try:
                async with asyncio.TaskGroup() as group:
                    group.create_task(self._passes(client))
                    group.create_task(self._events(client))
            except ExceptionGroup as failed:
                # One task failed and the group cancelled the other: report the
                # cause itself, so the caller sees a connection error, not a group.
                # A refusal anywhere in the group is the cause that matters: it
                # decides whether the feed retries slowly or as a lost connection.
                raise self._cause_of(failed) from failed
        finally:
            self._arrivals.refresh(None)
            await client.close()

    async def _events(self, client: DaemonConnection) -> None:
        while True:
            event = await client.next_event()
            self._take(event)
            await self._refresh(client)
            self._pass.set()

    def _take(self, event: Event) -> None:
        if event.kind == "channel_check_request":
            data = event.data
            token = data.get("token") if isinstance(data, dict) else None
            if isinstance(token, str) and token:
                self._emitter.owe_check(token)
            else:
                logger.warning(
                    "dropped a channel check request with no token (data: %r)", data
                )
        elif event.kind == "recovered":
            self._emitter.reconnected()
        else:
            self._arrivals.count(event)

    async def _refresh(self, client: DaemonConnection) -> ArrivalsSnapshot | None:
        ticket = self._hub.ticket()
        data = cast("dict[str, object]", await self._data(client, "arrivals"))
        try:
            snapshot = ArrivalsSnapshot.of(data)
        except ValueError as exc:
            self._arrivals.refresh(None)
            # A reply this client cannot read must not end a healthy subscription:
            # the last good display stays, and each cause is said once.
            if str(exc) not in self._logged:
                self._logged.add(str(exc))
                logger.warning("biffd sent arrivals that cannot be read: %s", exc)
            return None
        after_gap = self._arrivals.mesg_on is None
        self._arrivals.refresh(snapshot)
        if after_gap:
            self._logged.clear()  # the next refusal is news again
            self._told.clear()
            self._arrivals.subscribed()  # count talk queued before a usable reply
        await self._hub.show(snapshot, ticket)
        return snapshot

    @staticmethod
    async def _data(client: DaemonConnection, method: str) -> object:
        reply = await client.request(method)
        if not isinstance(reply, dict) or not isinstance(reply.get("data"), dict):
            msg = f"biffd answered {method} without its data"
            raise ConnectionError(msg)
        return reply["data"]

    async def _passes(self, client: DaemonConnection) -> None:
        """Run the emitter once per poke; pokes that arrive together are one pass.

        Each pass starts from a fresh snapshot, read from biffd each time: a
        ``mesg`` turned back on, or a read, changes what is owed without any
        event.
        """
        receipts = client.receipts if isinstance(client, ReceiptSource) else None
        listener = receipts.listening(self.poke) if receipts else nullcontext()
        with listener:
            delay: float | None = None
            retry = self._retry
            while True:
                with suppress(TimeoutError):
                    await asyncio.wait_for(self._pass.wait(), delay)
                self._pass.clear()
                snapshot = await self._refresh(client)
                if snapshot is None:
                    delay = retry
                    retry = min(2 * retry, MAX_RETRY_SECONDS)
                    continue
                retry = self._retry
                if receipts is None:
                    await self._emitter.check()
                    delay = None
                else:
                    delay = await self._emitter.check_numbered(receipts, snapshot)
