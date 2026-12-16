"""The port the MCP server uses to turn biff on or off for a repo."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from biff.wire.marker_paths import Scope

__all__ = ["RepoToggle"]


class RepoToggle(Protocol):
    """Turn biff on or off for a repo and report what changed as text.

    ``cli`` builds the concrete toggle, so the MCP server needs no install
    code of its own.
    """

    def enable(
        self,
        root: Path,
        *,
        scope: Scope = Scope.LOCAL,
        refresh: bool = False,
        clear_opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> str:
        """Enable biff in *root* and return the report."""
        ...

    def disable(
        self, root: Path, *, scope: Scope = Scope.LOCAL, opt_out: bool = False
    ) -> str:
        """Disable biff in *root* and return the report."""
        ...

    def status(self, root: Path) -> str:
        """Describe whether biff is on in *root* and which marker decided it."""
        ...
