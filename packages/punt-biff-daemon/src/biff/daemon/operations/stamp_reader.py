"""The port to the time a harness's hook last stamped a session as busy."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime

__all__ = ["StampReader"]


class StampReader(Protocol):
    """The time the harness's hook last stamped a session as busy."""

    def touched_at(self) -> datetime | None:
        """Return when the hook last stamped, or ``None`` if it never has.

        Raises:
            OSError: The stamp exists but cannot be read.
        """
        ...
