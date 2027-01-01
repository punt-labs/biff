"""Build again, at daemon start, the harness sessions the last run held."""

from __future__ import annotations

import asyncio
import logging
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar, Self, final

from biff.daemon.domain.relay_errors import RELAY_ERRORS
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.resolver import ResolveError
from biff.daemon.operations.session_end import RETENTION_SECONDS
from biff.wire.relay_seed import RelayConflictError, RelaySeed
from biff.wire.session_id import CLAUDE_CODE_ROLE
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from biff.daemon.operations.attachment import Attachment
    from biff.daemon.operations.core import DaemonCore
    from biff.daemon.operations.harness_record_port import (
        HarnessRecordStore,
        KeptSession,
    )
    from biff.wire.frame_client import Hello

__all__ = ["SessionRestore"]

logger = logging.getLogger(__name__)


@final
class SessionRestore:
    """Gives a restarted daemon the sessions it held, so none of them is forgotten.

    Each kept session is opened as a client that connected and left, which is
    what a session with no connection is: retention, an end, and the mail waiting
    in its relay inbox then reach it as for any session, and a hello reattaches
    it.  Its retention clock resumes from when its last connection left.
    """

    __slots__ = ("_claims", "_core", "_kept", "_pass", "_records", "_retry")

    RETRY_DELAYS: ClassVar[tuple[float, ...]] = (5.0, 15.0, 45.0)
    """Seconds to wait before each further try while the daemon runs."""
    MAX_FAILED_STARTS: ClassVar[int] = 5
    """Starts in a row that may fail to build a session before its record is dropped."""
    CONCURRENCY: ClassVar[int] = 8
    """Kept sessions opened at once, so one slow relay does not hold up the rest."""

    _core: DaemonCore
    _records: HarnessRecordStore
    _pass: asyncio.Task[None] | None
    _retry: asyncio.Task[None] | None
    _kept: tuple[KeptSession, ...]
    _claims: dict[SessionKey, tuple[AsyncExitStack, bool]]

    def __new__(cls, records: HarnessRecordStore, core: DaemonCore) -> Self:
        """Restore the sessions *records* keeps into *core*'s table."""
        self = super().__new__(cls)
        self._records = records
        self._core = core
        self._pass = None
        self._retry = None
        self._kept = ()
        self._claims = {}
        return self

    async def claim(self) -> None:
        """Load the kept sessions and hold the key of each, before any client can ask.

        A hello, an end or a prompt hook for a kept session then waits for its
        restore instead of finding nothing.  An unreadable store fails here, so
        the start fails with it.  Call it before the listener binds.
        """
        self._kept = self._records.load()
        for kept in self._kept:
            key = SessionKey.of(kept.hello)
            if key in self._claims:
                continue
            stack = AsyncExitStack()
            self._claims[key] = (
                stack,
                await stack.enter_async_context(self._core.sessions.restoring(key)),
            )

    def begin(self) -> None:
        """Restore the claimed sessions in the background, so the caller need not wait.

        The listener can already be answering.  A client that arrives for a kept
        session waits for that one session and then finds it.  :meth:`stop` ends
        the restore and lets go of the keys it still holds.
        """
        self._pass = spawn_supervised(self._run(self._kept), "session restore pass")

    async def _run(self, kept: tuple[KeptSession, ...]) -> None:
        """Restore every kept session, then keep trying those that failed.

        A record that cannot be restored never stops the start: it is counted, and
        tried again after each delay in :attr:`RETRY_DELAYS` and at the next start,
        until :attr:`MAX_FAILED_STARTS` starts in a row have failed.  A record
        whose repository is gone is dropped at once.
        """
        gate = asyncio.Semaphore(self.CONCURRENCY)

        async def restore(one: KeptSession) -> bool:
            async with gate:
                return await self._restore(one)

        done = await asyncio.gather(*(restore(k) for k in kept))
        failed = [k for k, ok in zip(kept, done, strict=True) if not ok]
        logger.info(
            "restored %d of %d kept sessions, %d failed",
            len(kept) - len(failed),
            len(kept),
            len(failed),
        )
        dropped = [await self._count_failure(k) for k in failed]
        failed = [k for k, gone in zip(failed, dropped, strict=True) if not gone]
        if failed:
            self._retry = spawn_supervised(self._retry_later(failed), "session restore")

    async def finished(self) -> None:
        """Wait until the first pass over the kept sessions has ended.

        A session it could not open is then in the retry, not unrestored.
        """
        if self._pass is not None:
            await asyncio.wait({self._pass})

    async def stop(self) -> None:
        """Stop restoring, and trying again, the sessions that have not come back."""
        # The pass goes first: it is what spawns the retry, so the retry is read
        # only after the pass has ended.
        await self._cancel(self._pass)
        await self._cancel(self._retry)
        self._pass = self._retry = None
        claims, self._claims = self._claims, {}
        for stack, _ in claims.values():
            await stack.aclose()

    @staticmethod
    async def _cancel(task: asyncio.Task[None] | None) -> None:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _retry_later(self, failed: list[KeptSession]) -> None:
        for delay in self.RETRY_DELAYS:
            await asyncio.sleep(delay)
            failed = [k for k in failed if not await self._restore(k)]
            if not failed:
                return
        for kept in failed:
            logger.error(
                "session %s could not be restored while the daemon ran; its record "
                "is kept for the next start",
                kept.hello.session_id,
            )

    async def _restore(self, kept: KeptSession) -> bool:
        """Open the session dormant; ``False``: try again, ``True``: done or dropped.

        Whatever goes wrong with this one session is its own failure: the others
        are still restored.
        """
        key = SessionKey.of(kept.hello)
        try:
            async with self._held(key) as free:
                return await self._restore_free(kept) if free else True
        except Exception:
            logger.exception("could not restore session %s", kept.hello.session_id)
            return False

    @asynccontextmanager
    async def _held(self, key: SessionKey) -> AsyncGenerator[bool]:
        """Hold *key*: the claim taken before the listener, else take it now."""
        claim = self._claims.pop(key, None)
        if claim is None:
            async with self._core.sessions.restoring(key) as free:
                yield free
            return
        stack, free = claim
        try:
            yield free
        finally:
            await stack.aclose()

    async def _restore_free(self, kept: KeptSession) -> bool:
        """Restore a session the table does not hold, with its key held."""
        hello = kept.hello
        if kept.relay_seed != self._core.relay_seed.identity():
            return self._keep_dormant(
                kept,
                RelaySeed.explain_change(
                    kept.relay_seed, self._core.relay_seed.identity()
                ),
            )
        try:
            async with asyncio.timeout(self._core.attach_timeout):
                attachment = await self._open(hello)
        except ResolveError:
            if self._repository_gone(kept):
                return True
            logger.exception(
                "could not restore session %s: the configuration under %s is "
                "unusable; fix it and the next try restores the session",
                hello.session_id,
                hello.cwd,
            )
            return False
        except RelayConflictError as exc:
            return self._keep_dormant(kept, str(exc))
        except (TimeoutError, *RELAY_ERRORS):
            logger.warning(
                "could not restore session %s", hello.session_id, exc_info=True
            )
            return False
        except Exception:
            logger.exception("could not restore session %s", hello.session_id)
            return False
        self._rest(kept, attachment)
        return True

    def _repository_gone(self, kept: KeptSession) -> bool:
        """Drop the record, and say ``True``, if the session's repository is gone."""
        try:
            if Path(kept.hello.cwd).is_dir():
                return False
        except OSError:
            return False  # not known to be gone, so the record stays
        self._drop(kept, "its repository is gone")
        return True

    def _rest(self, kept: KeptSession, attachment: Attachment | None) -> None:
        """Leave the opened session dormant, or drop the record if its row is gone."""
        if attachment is None:
            self._drop(kept, "its relay row is gone: it ended, or aged out while down")
            return
        since = kept.dormant_since or datetime.now(UTC)
        attachment.detach()
        attachment.session.life.rest_for((datetime.now(UTC) - since).total_seconds())
        self._records.mark(SessionKey(kept.hello.session_id, CLAUDE_CODE_ROLE), since)

    def _keep_dormant(self, kept: KeptSession, why: str) -> bool:
        """Leave the record unopened and say why, until its relay row is gone anyway.

        The record is never dropped for the seed alone.  Dormant for longer than a
        relay row lives, the session is gone from any relay, so the record is
        dropped then; one with no dormant time yet starts its clock now.
        """
        session_id = kept.hello.session_id
        since = kept.dormant_since
        if since is None:
            self._records.mark(
                SessionKey(session_id, CLAUDE_CODE_ROLE), datetime.now(UTC)
            )
        elif (datetime.now(UTC) - since).total_seconds() > RETENTION_SECONDS:
            self._drop(
                kept, f"dormant past the {RETENTION_SECONDS:g}s a relay row lives"
            )
            return True
        logger.warning(
            "session %s is kept dormant: %s; it comes back when biffd runs with "
            "the relay settings it was opened under",
            session_id,
            why,
        )
        return True

    async def _open(self, hello: Hello) -> Attachment | None:
        """Open the session of *hello*; ``None``: the relay no longer lists it.

        A session that ended leaves no row, so a record that outlived its end (the
        delete failed) is not brought back, and neither is one whose row aged out.
        """
        core = self._core
        resolved = await core.resolver.resolve(hello)
        routing = SessionRouting(hello.session_id, role=SessionKey.of(hello).role)
        relay = core.pool.acquire(resolved)
        if await relay.get_session(routing.session_key(resolved.config.user)) is None:
            return None
        return await core.sessions.open_guarded(
            hello, resolved, core.pool, restoring=True
        )

    async def _count_failure(self, kept: KeptSession) -> bool:
        """Count a failed start; drop the record, and say so, once too many failed.

        Counted with the key held and only while the table does not hold the
        session: a client that opened it meanwhile owns its record.
        """
        key = SessionKey(kept.hello.session_id, CLAUDE_CODE_ROLE)
        async with self._core.sessions.restoring(key) as free:
            if not free or self._records.failed(key) < self.MAX_FAILED_STARTS:
                return False
            self._drop(
                kept, f"{self.MAX_FAILED_STARTS} starts in a row failed to restore it"
            )
            return True

    def _drop(self, kept: KeptSession, why: str) -> None:
        """Forget the record.

        The mail waiting in the session's relay inbox stays there: forwarding it
        needs the relay, and *why* is that the relay cannot be reached from the
        record.
        """
        session_id = kept.hello.session_id
        logger.error("dropping the record of session %s: %s", session_id, why)
        self._records.remove(SessionKey(session_id, CLAUDE_CODE_ROLE))
