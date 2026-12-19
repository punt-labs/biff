"""Whether the GitHub CLI is logged in, for ``biff doctor``."""

from __future__ import annotations

import subprocess
from contextlib import suppress
from typing import Self, final

from biff.wire.process_run import ProcessRun

__all__ = ["GhCli"]


@final
class GhCli:
    """The GitHub CLI at one path."""

    __slots__ = ("_path", "_timeout")

    _path: str
    _timeout: float

    def __new__(cls, path: str, timeout: float = 10.0) -> Self:
        """Hold the executable at *path*; each probe waits at most *timeout*."""
        self = super().__new__(cls)
        self._path = path
        self._timeout = timeout
        return self

    def is_authenticated(self) -> bool:
        """Return whether ``gh auth status`` succeeds.

        A ``gh`` that stalls, on a keychain prompt or a wedged network call,
        counts as not logged in so ``biff doctor`` still finishes.
        """
        run = ProcessRun([self._path, "auth", "status"], timeout=self._timeout)
        with suppress(subprocess.TimeoutExpired):
            return run.capture_text().returncode == 0
        return False
