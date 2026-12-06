"""Whether biff is off in the checkout a server was started in."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Self, final

from biff.marker_error import UnreadableMarkerError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path

# The reading one tool call took, with the checkout it answers for and the task
# that took it.  Every reader inside the call sees it, so a marker toggled
# mid-call cannot make one reader attach a session and another refuse the call.
# A task spawned inside the call copies the context and so the pin, but it can
# outlive the call: only the task that took the pin answers with it.  A worker
# thread has no task; one inside the call (a sync tool, ``asyncio.to_thread``)
# ends before the call does, so it answers with the pin.
# Outside a call it names no checkout, so every checkout reads the markers.
_PINNED: ContextVar[tuple[int, bool, asyncio.Task[object] | None]] = ContextVar(
    "biff_checkout_reading", default=(0, False, None)
)


@final
@dataclass(frozen=True, slots=True)
class Checkout:
    """The checkout a server serves, and how it decides biff is off there.

    A real ``biff mcp`` process follows the enablement markers on disk, so
    enabling or disabling biff takes effect without a restart: build it with
    :meth:`following`, given the reader of the markers.  Any other server holds
    a fixed answer: :meth:`fixed`.  Either way the checkout holds one reader, so
    no checkout can hold two answers.  The reader is passed in because the entry
    point that starts the server is what knows how markers are read.
    """

    # None when the server was started outside any checkout: there is no marker
    # to read, and the tools that act on a checkout refuse.
    repo_root: Path | None
    # Whether biff is enabled here; for a fixed answer it never changes.
    enabled: Callable[[], bool]
    # True when *enabled* reads the markers on disk, so the answer can change.
    follows: bool

    @classmethod
    def fixed(cls, repo_root: Path | None, *, dormant: bool) -> Self:
        """Return a checkout whose answer never changes."""
        return cls(repo_root, partial(bool, not dormant), follows=False)

    @classmethod
    def following(cls, repo_root: Path | None, markers: Callable[[], bool]) -> Self:
        """Return a checkout that reads *markers* for every answer."""
        return cls(repo_root, markers, follows=True)

    @property
    def follow_enablement(self) -> bool:
        """Whether the answer comes from the markers on disk."""
        return self.follows

    @property
    def off(self) -> bool:
        """Whether biff is off here, from the current markers when following them.

        Outside :meth:`pinned` each read of the markers is a separate answer.
        Inside it, every read answers with the one the pin took.

        Raises:
            UnreadableMarkerError: A marker exists that biff may not read.  Neither
                on nor off is known, so it never reads as off: a tool call fails naming
                the path, and the startup and watcher boundaries log it.
        """
        owner, off, task = _PINNED.get()
        return off if self._holds(owner, task) else self._read()

    @contextmanager
    def pinned(self) -> Generator[bool]:
        """Read the markers once and answer with it until the block ends.

        Yields whether biff is off.  The pin belongs to the running task, so
        concurrent calls each keep their own reading, and a task started inside
        the block reads the markers afresh.  A worker thread the block runs code
        in answers with the pin.  Pinning again in the task that holds the pin
        keeps its reading.

        Raises:
            UnreadableMarkerError: As :attr:`off`; nothing is pinned.
        """
        owner, held, task = _PINNED.get()
        if self._holds(owner, task):
            yield held  # this call already holds a reading: keep it
            return
        off = self._read()
        token = _PINNED.set((id(self), off, self._task()))
        try:
            yield off
        finally:
            _PINNED.reset(token)

    def _holds(self, owner: int, task: asyncio.Task[object] | None) -> bool:
        """Whether the pin is this checkout's and this code runs inside its call.

        The task that took it is inside; so is a worker thread, which has no task.
        """
        return (owner, self._task()) in {(id(self), task), (id(self), None)}

    @staticmethod
    def _task() -> asyncio.Task[object] | None:
        """Return the running task, or ``None`` outside one."""
        try:
            return asyncio.current_task()
        except RuntimeError:
            return None

    def _read(self) -> bool:
        try:
            return not self.enabled()
        except OSError as exc:
            msg = f"biff cannot read {exc.filename}: {exc.strerror}"
            raise UnreadableMarkerError(msg) from exc
