"""One tool call's reading of whether biff is off in its checkout."""

from __future__ import annotations

import asyncio
import threading
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["CheckoutReading"]


@final
class CheckoutReading:
    """One tool call's reading of the markers, taken by the call's first reader.

    Every reader inside the call answers with it, so a marker toggled mid-call
    cannot make one reader attach a session and another refuse the call.  The
    reading is closed when the call ends; nothing answers with it after that.
    """

    __slots__ = ("_off", "_open", "_owner", "_task", "_thread")
    _owner: int  # id() of the checkout it answers for
    _task: asyncio.Task[object] | None  # the task that reserved it
    _thread: int  # the thread that reserved it
    _open: bool  # False once the call has ended
    _off: bool | None  # None until the call's first reader takes the reading

    def __new__(cls, owner: int) -> Self:
        """Reserve a reading for checkout *owner*, to be taken by its first reader."""
        self = super().__new__(cls)
        self._owner = owner
        self._task = CheckoutReading.running()
        self._thread = threading.get_ident()
        self._open = True
        self._off = None
        return self

    def admits(self, owner: int) -> bool:
        """Whether code running now asks for checkout *owner* from inside the call.

        Inside are the task that reserved the reading and, while the call lasts,
        a worker thread it runs code in.  A task the call spawns copies the
        context but can outlive the call, and a loop callback runs on the loop's
        thread after the call may have ended, so neither is inside.
        """
        task = CheckoutReading.running()
        here = (owner, self._open, task is self._task if task else self._elsewhere())
        return here == (self._owner, True, True)

    def answer(self, read: Callable[[], bool]) -> bool:
        """Return the reading, taking it with *read* if no reader has yet."""
        if self._off is None:
            self._off = read()
        return self._off

    def renew(self, read: Callable[[], bool]) -> bool:
        """Take the reading again with *read*; while the call lasts, it is kept."""
        off = read()
        if self._open:
            self._off = off
        return off

    def close(self) -> None:
        """End the reading with its call; code still running then reads afresh."""
        self._open = False
        self._off = None

    def _elsewhere(self) -> bool:
        return self._open and threading.get_ident() != self._thread

    @staticmethod
    def running() -> asyncio.Task[object] | None:
        """Return the running task, or ``None`` outside one."""
        try:
            return asyncio.current_task()
        except RuntimeError:
            return None
