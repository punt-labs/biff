"""What a stopping daemon gives back to the relay before it lets go of it."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.operations.held_mail import refile_held_mail
from biff.daemon.operations.uncancellable import Uncancellable

if TYPE_CHECKING:
    from collections.abc import Iterable

    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.sessions import Session
    from biff.daemon.operations.spill import Spill

__all__ = ["Handback"]

logger = logging.getLogger(__name__)


@final
class Handback:
    """Returns the mail a stopping daemon holds, then closes the relays.

    A consuming relay removed that mail at fetch, and a read still fetching when
    the daemon stops finishes after its caller left: the mail would exist only
    in the memory of a process that is about to exit, so a restart would not
    find it.

    Each step has a budget that leaves room for the next: a few seconds for the
    listener to close, a few for reads in flight, then the held mail as long as
    it takes within a last budget; :attr:`STOP_SECONDS` is the sum, and the
    supervisor waits longer than that before it kills the process.  What a read
    that is still running has not yet taken stays in the relay.  Everything held
    is written to the spill file as soon as the outboxes are sealed, before any
    of it is filed, so a process killed at any point after that has the mail on
    disk; what is filed is removed from the file as it goes.  What is fetched
    after the seal is spilled too, and the next start files it back once it is
    listening.
    """

    CLOSE_SECONDS: ClassVar[float] = 5.0
    """The most the stop waits for the listener to close its connections."""
    SETTLE_SECONDS: ClassVar[float] = 5.0
    REFILE_SECONDS: ClassVar[float] = 15.0
    POOL_CLOSE_SECONDS: ClassVar[float] = 8.0
    """The most the stop waits for the relays to close (they close in parallel)."""
    STOP_SECONDS: ClassVar[float] = (
        CLOSE_SECONDS + SETTLE_SECONDS + REFILE_SECONDS + POOL_CLOSE_SECONDS
    )
    LOCK_SECONDS: ClassVar[float] = 2.0
    """How long to wait for a read of a session to let go of it before spilling."""

    __slots__ = ("_core", "_spill")

    _core: DaemonCore
    _spill: Spill

    def __new__(cls, core: DaemonCore, spill: Spill) -> Self:
        """Bind the stop to the daemon core whose mail it gives back and *spill*."""
        self = super().__new__(cls)
        self._core = core
        self._spill = spill
        return self

    async def close_relays(self) -> None:
        """Let started reads finish, give back held mail, and close the relays.

        Reads get :attr:`SETTLE_SECONDS` to finish; those still running after
        that are left, and the mail held so far is given back, within
        :attr:`REFILE_SECONDS` in all.  Whatever could not be given back, or
        arrives from a read that ends later, goes to the spill for the next start.
        The relays are closed even if giving the mail back raised, within
        :attr:`POOL_CLOSE_SECONDS`: a relay on a half-open network must not keep
        the stop past the supervisor's deadline.
        """
        try:
            await Uncancellable.settle(Handback.SETTLE_SECONDS)
            await self._give_back()
        finally:
            try:
                async with asyncio.timeout(Handback.POOL_CLOSE_SECONDS):
                    await self._core.pool.close()
            except TimeoutError:
                logger.warning(
                    "the relays did not close within %g s; stopping anyway",
                    Handback.POOL_CLOSE_SECONDS,
                )

    async def _give_back(self) -> None:
        """Spill everything held, then file it back and remove what was filed."""
        self._core.sessions.seal(self._spill.hold)  # after the wait; later ones too
        sessions = self._core.sessions.snapshot()
        # The durable copy first.
        unspilled = self._spill_all(sessions.values(), self._spill)
        try:
            async with asyncio.timeout(Handback.REFILE_SECONDS):
                for key, session in sessions.items():
                    try:
                        await self._refile_one(session, self._spill, unspilled)
                    except RELAY_ERRORS:
                        logger.warning(
                            "could not give back the mail held for session %s",
                            key.session_id,
                            exc_info=True,
                        )
        except TimeoutError:
            logger.error(
                "%d held messages were not given back within %g s; %s",
                sum(len(s.outbox) for s in sessions.values()),
                Handback.REFILE_SECONDS,
                self._where(unspilled),
            )

    @staticmethod
    def _where(unspilled: set[str]) -> str:
        """Say where the mail that was not given back is, from what was spilled."""
        if not unspilled:
            return "it is in the spill"
        return (
            "the mail of sessions "
            f"{', '.join(sorted(unspilled))} could not be spilled and is in memory only"
        )

    @staticmethod
    async def _refile_one(session: Session, spill: Spill, unspilled: set[str]) -> None:
        """Give back *session*'s held mail while no read of it is mid-fetch.

        A read fetching under the session's lock could take the copy this files
        back before the original is let go, and lose both.  So the lock is taken
        first; if a read keeps it past :attr:`LOCK_SECONDS` the mail stays in the
        spill, and the read's own late fetch goes there too.  What was filed
        (the outbox no longer holds it) is removed from the spill, even when the
        budget ends the filing midway.
        """
        async with AsyncExitStack() as held:
            try:
                async with asyncio.timeout(Handback.LOCK_SECONDS):
                    await held.enter_async_context(session.hold.exclusive())
            except TimeoutError:
                logger.warning(
                    "a read of session %s is still fetching; its held mail is not "
                    "given back, and %s",
                    session.session_id,
                    "it stays in the spill"
                    if session.session_id not in unspilled
                    else "it could not be spilled and is in memory only",
                )
                return
            before = session.outbox.held()
            try:
                await refile_held_mail(session)
            finally:
                still = {m.id for m in session.outbox.held()}
                spill.release(session, [m for m in before if m.id not in still])

    @staticmethod
    def _spill_all(sessions: Iterable[Session], spill: Spill) -> set[str]:
        """Spill what each session holds; return the ids of those that could not be.

        One failing does not stop the rest.
        """
        failed: set[str] = set()
        for session in sessions:
            try:
                stored = spill.hold(session, session.outbox.held())
            except Exception:
                logger.exception(
                    "could not spill the mail held for session %s", session.session_id
                )
                stored = False
            if not stored:
                failed.add(session.session_id)
        return failed
