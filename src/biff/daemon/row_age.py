"""How recently this process wrote a presence row."""

from __future__ import annotations

import time
from typing import ClassVar, Self, final

__all__ = ["RowAge"]


@final
class RowAge:
    """When this process last wrote a new presence row, and whether that is recent.

    A command this soon after the write finds the row as fresh as a touch would
    leave it, and the touch costs several relay round trips.
    """

    __slots__ = ("_written",)

    FRESH_SECONDS: ClassVar[float] = 5.0

    _written: float | None  # monotonic time of the write; none before one

    def __new__(cls) -> Self:
        """Create the age of a row that this process has not written."""
        self = super().__new__(cls)
        self._written = None
        return self

    def written(self) -> None:
        """Note that a new row was written now."""
        self._written = time.monotonic()

    def holds_command(self, *, opened: bool) -> bool:
        """Say whether the row already holds the time of the command *opened* names.

        Only the command that opened the session can be held, and only by a row
        written a moment ago; a second ask says no.
        """
        fresh = self._spend_if_fresh()
        return opened and fresh

    def _spend_if_fresh(self) -> bool:
        written, self._written = self._written, None
        return written is not None and time.monotonic() - written < self.FRESH_SECONDS
