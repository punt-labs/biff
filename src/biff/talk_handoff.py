"""Whether a talk frame reached the connection, and how a failed send is worded."""

from __future__ import annotations

from traceback import walk_tb
from typing import TYPE_CHECKING, Self, final

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["Handoff"]


@final
class Handoff:
    """Whether a frame's publish reached the connection.

    A publish cut off before then never left this process, so the frame can go
    again; one cut off after may already be with the relay.  A frame whose
    reason can lapse while the connection is dialled (an invite whose talk the
    session has left) is asked once more, with the connection in hand, whether
    it is still wanted; one that is not is never handed over.
    """

    __slots__ = ("_marked", "_wanted")

    _marked: bool
    _wanted: Callable[[], bool]

    def __new__(cls, still_wanted: Callable[[], bool] = lambda: True) -> Self:
        """Create a handoff the publish has not reached yet."""
        self = super().__new__(cls)
        self._marked = False
        self._wanted = still_wanted
        return self

    @property
    def marked(self) -> bool:
        """Whether the frame was handed to the connection."""
        return self._marked

    def mark(self) -> None:
        """Record that the frame was handed to the connection."""
        self._marked = True

    def hand_over(self) -> bool:
        """Mark the handoff if the frame is still wanted; say whether it goes."""
        if self._wanted():
            self.mark()
        return self._marked

    @staticmethod
    def failure(exc: BaseException) -> str:
        """Describe the failed stage and innermost source, never exception content."""
        step = location = "unknown"
        for frame, line in walk_tb(exc.__traceback__):
            module = frame.f_globals.get("__name__", "unknown")
            function = frame.f_code.co_name
            if frame.f_code.co_qualname == "TalkFrame.publish":
                # publish binds nc only after connection acquisition succeeds.
                step = "publish" if "nc" in frame.f_locals else "connection"
            location = f"{module}/{function}:{line}"
        return f"step={step} error={type(exc).__name__} source={location}"
