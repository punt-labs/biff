"""A timer that runs one piece of async work when it fires."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from biff.wire.unloggable import UnloggableError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

__all__ = ["OneShotTimer"]

logger = logging.getLogger(__name__)


@final
class OneShotTimer:
    """A timer that runs one piece of async work when it fires, then waits to be armed.

    Arming replaces any earlier arming.  A firing in progress is its own task,
    so :meth:`stop` can end it and wait for it.
    """

    __slots__ = ("_handle", "_on_error", "_task", "_work")

    _work: Callable[[], Awaitable[None]]
    _on_error: Callable[[Exception], None]
    # None: not armed / no firing in progress.
    _handle: asyncio.TimerHandle | None
    _task: asyncio.Task[None] | None

    def __new__(
        cls,
        work: Callable[[], Awaitable[None]],
        on_error: Callable[[Exception], None],
    ) -> Self:
        """Run *work* on each firing; hand what it raises to *on_error*."""
        self = super().__new__(cls)
        self._work = work
        self._on_error = on_error
        self._handle = None
        self._task = None
        return self

    @property
    def armed(self) -> bool:
        """Whether a firing is waiting for its time."""
        return self._handle is not None

    def arm(self, delay: float) -> None:
        """Fire in *delay* seconds, instead of at any earlier time."""
        self.cancel()
        self._handle = asyncio.get_running_loop().call_later(delay, self._fire)

    def cancel(self) -> None:
        """Disarm the timer; a firing already in progress carries on."""
        if self._handle is not None:
            self._handle.cancel()
            self._handle = None

    async def stop(self) -> None:
        """Disarm, end a firing in progress and wait for it to finish."""
        self.cancel()
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
            # Not a suppress: a cancellation aimed at the caller must reach it.
            await asyncio.gather(task, return_exceptions=True)

    def _fire(self) -> None:
        self._handle = None  # this handle has fired; the work may arm the next one
        self._task = asyncio.ensure_future(self._run())

    async def _run(self) -> None:
        try:
            await self._work()
        except Exception as exc:  # a bug in the work, not a transport failure
            logger.debug(
                "deferred work failed", exc_info=UnloggableError.traceable(exc)
            )
            self._on_error(exc)
