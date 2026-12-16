"""Work a session's tool descriptions run apart from the request that asked."""

from __future__ import annotations

import asyncio
import logging
from contextvars import Context
from typing import TYPE_CHECKING, Self, final

from fastmcp.server.dependencies import get_context

from biff.server.handshake_delivery import HandshakeDelivery
from biff.wire.unloggable import UnloggableError

if TYPE_CHECKING:
    from collections.abc import Coroutine

    from mcp.server.session import ServerSession

__all__ = ["BackgroundWork"]

logger = logging.getLogger(__name__)


@final
class BackgroundWork:
    """The background tasks of one followed session, and whether it is closed.

    A closed session draws nothing more, so work handed in while closed is
    closed unstarted, and closing cancels what is still running.
    """

    __slots__ = ("_closed", "_tasks")

    _tasks: set[asyncio.Task[None]]
    _closed: bool

    def __new__(cls) -> Self:
        """Start open, with nothing running."""
        self = super().__new__(cls)
        self._tasks = set()
        self._closed = False
        return self

    @property
    def closed(self) -> bool:
        """Whether the session draws nothing more."""
        return self._closed

    def open(self) -> None:
        """Run work again."""
        self._closed = False

    def close(self) -> None:
        """Run no more work, and cancel what is still running."""
        self._closed = True
        self.cancel()

    def cancel(self) -> None:
        """Cancel every task still running."""
        for task in tuple(self._tasks):
            task.cancel()

    def run(self, work: Coroutine[object, object, None]) -> None:
        """Run *work* in the background, apart from the calling request.

        A tool whose reply carries what biffd took off the session refreshes
        this way: awaited, a cancelled refresh would lose the reply, and biffd
        cannot give it again.  The calling client is still kept, as an awaited
        refresh would keep it.
        """
        if self._closed:
            work.close()
            return
        # A fresh context: a timer set inside a request would otherwise carry that
        # request, and a notification sent from it would go to a call that is over.
        later = self._after(self.caller(), work)
        # Named for *work*, so a failure logged later says which work it was.
        task = asyncio.create_task(later, name=repr(work), context=Context())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        # However the task ends -- even cancelled by a close before its first
        # step -- *work* is closed; closing work that ran is a no-op.
        task.add_done_callback(lambda _task: work.close())
        task.add_done_callback(self._failed)

    @staticmethod
    def caller() -> ServerSession | None:  # None: not inside a request
        """Return the session of the request being served, if one is."""
        try:
            return get_context().session
        except RuntimeError:
            return None

    @classmethod
    async def remember_client(cls, caller: ServerSession | None = None) -> None:
        """Keep the handshake session of the client calling, to notify it later.

        A client of the legacy handshake can be told of a changed description only
        on the session it initialised; the event that changes one arrives on the
        feed, in no request, so a tool call is where the session is seen.  Work
        run later passes the *caller* it saw, since it runs in no request.
        """
        session = caller or cls.caller()
        if session is not None:
            await HandshakeDelivery.for_process().capture_session(session)

    @staticmethod
    def _failed(task: asyncio.Task[None]) -> None:
        """Log what background work failed with: no caller awaits it."""
        if task.cancelled() or (error := task.exception()) is None:
            return
        logger.warning(
            "background description work %s failed: %s",
            task.get_name(),
            UnloggableError.loggable(error),
            exc_info=UnloggableError.traceable(error),
        )

    @classmethod
    async def _after(
        cls,
        caller: ServerSession | None,  # None: run was called in no request
        work: Coroutine[object, object, None],
    ) -> None:
        """Keep *caller*, then run *work*, which runs even if keeping fails.

        Keeping the caller only lets a later change reach it; the refresh is
        what the session's descriptions depend on.
        """
        try:
            await cls.remember_client(caller)
        except Exception:  # the root of a background task: nothing else sees it
            logger.warning("could not keep the calling client", exc_info=True)
        await work
