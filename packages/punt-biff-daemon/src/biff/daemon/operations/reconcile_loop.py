"""A background loop that runs a check on a fixed interval."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.tasks import spawn_supervised

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

__all__ = ["ReconcileLoop"]

logger = logging.getLogger(__name__)


@final
class ReconcileLoop:
    """Runs a check every interval and releases what it holds when stopped.

    A check that raises is logged and tried again on the next tick: a bug in it
    must not end the feed for the session, nor go unlogged.
    """

    __slots__ = ("_check", "_interval", "_name", "_release", "_task")

    _check: Callable[[], Awaitable[None]]
    _release: Callable[[], Awaitable[None]]
    _interval: float
    _name: str
    _task: asyncio.Task[None] | None

    def __new__(
        cls,
        name: str,
        interval: float,
        check: Callable[[], Awaitable[None]],
        release: Callable[[], Awaitable[None]] | None = None,
    ) -> Self:
        """Create a stopped loop that checks every *interval* seconds."""
        self = super().__new__(cls)
        self._name = name
        self._interval = interval
        self._check = check
        self._release = release or ReconcileLoop._nothing
        self._task = None
        return self

    @property
    def running(self) -> bool:
        """Whether the loop has been started and not stopped."""
        return self._task is not None

    def start(self) -> None:
        """Begin looping, unless already running."""
        if self._task is None or self._task.done():
            self._task = spawn_supervised(self._run(), self._name)

    def stop(self) -> None:
        """Stop looping; the release runs as the task ends."""
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def halt(self) -> None:
        """Stop looping and wait until the task, and its release, have finished."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _run(self) -> None:
        try:
            while True:
                try:
                    await self._check()
                except Exception:
                    logger.exception("%s check failed", self._name)
                await asyncio.sleep(self._interval)
        finally:
            await self._release()

    @staticmethod
    async def _nothing() -> None:
        """Release nothing: the default for a loop that holds nothing."""
