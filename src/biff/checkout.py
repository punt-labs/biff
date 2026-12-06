"""Whether biff is off in the checkout a server was started in."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Self, final

from fastmcp.exceptions import ToolError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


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

        Each read of the markers is a separate answer: a caller making one
        decision reads this once and passes the value on.

        Raises:
            ToolError: A marker exists that biff may not read.  Neither on nor
                off is known, so it never reads as off: a tool call fails naming
                the path, and the startup and watcher boundaries log it.
        """
        try:
            return not self.enabled()
        except OSError as exc:
            msg = f"biff cannot read {exc.filename}: {exc.strerror}"
            raise ToolError(msg) from exc
