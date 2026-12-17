"""Whether the GitHub CLI is logged in, for ``biff doctor``."""

from __future__ import annotations

from typing import Self, final

from biff.wire.process_run import ProcessRun

__all__ = ["GhCli"]


@final
class GhCli:
    """The GitHub CLI at one path."""

    __slots__ = ("_path",)

    _path: str

    def __new__(cls, path: str) -> Self:
        """Hold the executable at *path*."""
        self = super().__new__(cls)
        self._path = path
        return self

    def is_authenticated(self) -> bool:
        """Return whether ``gh auth status`` succeeds."""
        # No timeout: ``auth status`` only reads local state and the network.
        run = ProcessRun([self._path, "auth", "status"], timeout=None)
        return run.capture_text().returncode == 0
