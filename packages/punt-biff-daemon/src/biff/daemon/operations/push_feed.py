"""A session's push subscriptions: notices that mail or a wall arrived."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol, Self, final, runtime_checkable

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.domain.talk_latch import TalkNotifyLatch
from biff.daemon.operations.check_requests import CheckRequests
from biff.daemon.operations.reconcile_loop import ReconcileLoop
from biff.daemon.operations.wake_pokes import WakePokes

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.domain.wakes import Wakes
    from biff.daemon.operations.check_hop import CheckHop
    from biff.daemon.operations.cli_context import CliContext
    from biff.daemon.operations.talk_feed import (
        TalkClient,
        TalkMessage,
        TalkSubscription,
    )

__all__ = ["PushFeed", "PushTransport"]

logger = logging.getLogger(__name__)


@runtime_checkable
class PushTransport(Protocol):
    """A relay that pushes arrival notices: only the NATS relay does."""

    @property
    def connection_generation(self) -> int:
        """A token that rises each time the relay dials a new client."""
        ...

    def talk_notify_subject(self, session_key: str) -> str:
        """Return the subject a targeted message's wake poke rides."""
        ...

    def channel_check_subject(self, session_key: str) -> str:
        """Return the subject a doctor's channel check request rides."""
        ...

    def inbox_notify_subject(self, repo: str, user: str) -> str:
        """Return the subject a broadcast message's wake poke rides."""
        ...

    def wall_notify_subject(self, repo: str) -> str:
        """Return the subject a wall change's wake poke rides."""
        ...

    async def publish_channel_check_refusal(self, reply: str, reason: str) -> None:
        """Tell the doctor listening on *reply* why its request was refused."""
        ...

    async def get_nc(self) -> TalkClient:
        """Return the live NATS client."""
        ...


@final
class PushFeed:
    """Turns the relay's pokes for a session into wakes of its poll.

    The relay publishes a poke when mail or a wall arrives: a payload-less frame
    to the repository's subject for the user (broadcast mail) or the repository
    (a wall), and a frame without a talk type to the session's talk subject
    (mail addressed to it).  The feed pokes the session's :class:`Wakes` for each,
    so the poll reads the arrival at once instead of at its next interval.  It
    announces nothing itself: the poll decides what is new, so a poke that is
    duplicated or lost changes nothing.  As the talk feed does, it subscribes
    again when the relay dials a new client.
    """

    __slots__ = (
        "_check_requests",
        "_generation",
        "_handles",
        "_latch",
        "_loop",
        "_pokes",
        "_relay",
        "_repo",
        "_session_key",
        "_user",
    )

    _relay: Relay
    _session_key: str
    _user: str
    _repo: str
    _pokes: WakePokes
    _check_requests: CheckRequests
    _handles: list[TalkSubscription]
    _generation: int
    _latch: TalkNotifyLatch
    _loop: ReconcileLoop

    def __new__(
        cls,
        *,
        relay: Relay,
        session_key: str,
        user: str,
        repo: str,
        interval: float,
    ) -> Self:
        """Create a feed for *session_key*, checked every *interval* seconds."""
        self = super().__new__(cls)
        self._relay = relay
        self._session_key = session_key
        self._user = user
        self._repo = repo
        self._pokes = WakePokes()
        self._check_requests = CheckRequests(
            session_key,
            relay.publish_channel_check_refusal
            if isinstance(relay, PushTransport)
            else None,
        )
        self._handles = []
        self._generation = 0
        self._latch = TalkNotifyLatch.for_resubscribe(logger)
        self._loop = ReconcileLoop(
            f"push {session_key}", interval, self._reconcile, self._unsubscribe
        )
        return self

    @classmethod
    def of(cls, ctx: CliContext, interval: float) -> Self:
        """Create the feed of the session *ctx* describes."""
        return cls(
            relay=ctx.relay,
            session_key=ctx.session_key,
            user=ctx.user,
            repo=ctx.config.repo_name,
            interval=interval,
        )

    @property
    def wakes(self) -> Wakes:
        """The wake flags this feed sets."""
        return self._pokes.wakes

    @property
    def checks(self) -> CheckHop:
        """The channel check this feed's requests are made into."""
        return self._check_requests.hop

    def start(self) -> None:
        """Begin feeding, unless running or the relay pushes nothing."""
        if not isinstance(self._relay, PushTransport):
            return
        self._loop.start()

    def stop(self) -> None:
        """Stop feeding and release the subscriptions."""
        self._loop.stop()

    async def _reconcile(self) -> None:
        relay = self._relay
        if not isinstance(relay, PushTransport):
            return
        if self._handles and self._generation >= relay.connection_generation:
            return
        await self._unsubscribe()
        try:
            nc = await relay.get_nc()
            generation = relay.connection_generation
            taps: tuple[tuple[str, Callable[[TalkMessage], Awaitable[None]]], ...] = (
                (relay.talk_notify_subject(self._session_key), self._pokes.on_talk),
                (
                    relay.channel_check_subject(self._session_key),
                    self._check_requests.on_check,
                ),
                (
                    relay.inbox_notify_subject(self._repo, self._user),
                    self._pokes.on_poke,
                ),
                (relay.wall_notify_subject(self._repo), self._pokes.on_poke),
            )
            for subject, handler in taps:
                self._handles.append(await nc.subscribe(subject, cb=handler))
            self._generation = generation
            await nc.flush()
        except RELAY_ERRORS:
            await self._unsubscribe()
            self._latch.record_failure()
            return
        self._latch.record_success()

    async def _unsubscribe(self) -> None:
        handles, self._handles = self._handles, []
        for handle in handles:
            try:
                await handle.unsubscribe()
            except RELAY_ERRORS:
                logger.debug("push unsubscribe failed", exc_info=True)
