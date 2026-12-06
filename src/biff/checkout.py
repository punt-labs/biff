"""Whether biff is off in the checkout a server was started in."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@final
@dataclass(frozen=True, slots=True)
class Checkout:
    """The checkout a server serves, and how it decides biff is off there.

    A real ``biff mcp`` process follows the enablement markers on disk, so
    enabling or disabling biff takes effect without a restart: it is given
    *markers*, which reads them.  Any other server holds a fixed answer,
    ``dormant``.  The reader is passed in because the entry point that starts the
    server is what knows how markers are read.
    """

    # None when the server was started outside any checkout: there is no marker
    # to read, and the tools that act on a checkout refuse.
    repo_root: Path | None = None
    dormant: bool = False
    # None for a server with a fixed answer; absence is the contract.
    markers: Callable[[], bool] | None = None

    @property
    def follow_enablement(self) -> bool:
        """Whether the answer comes from the markers rather than ``dormant``."""
        return self.markers is not None

    @property
    def off(self) -> bool:
        """Whether biff is off here, from the current markers when following them."""
        if self.markers is None:
            return self.dormant
        return not self.markers()
