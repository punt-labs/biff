"""Run one fixed command line and capture its output."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Self, final

__all__ = ["ProcessRun"]


@final
class ProcessRun:
    """A command line the caller wrote out, run without a shell.

    Callers pass a literal argument list (an executable and its arguments),
    never text a user typed, so no shell is involved and nothing is parsed.
    The one process-launch check the repo's linter applies to a variable
    argument list is scoped to this module, so every caller launches through
    this class instead of repeating the exemption.
    """

    __slots__ = ("_argv", "_cwd", "_stdin", "_timeout")

    _argv: tuple[str, ...]
    # None waits as long as the program takes: callers that want no limit say so.
    _timeout: float | None
    # None runs in this process's own directory.
    _cwd: Path | None
    # None gives the program no input.
    _stdin: str | None

    def __new__(
        cls,
        argv: Sequence[str],
        *,
        timeout: float | None,
        cwd: Path | None = None,
        stdin: str | None = None,
    ) -> Self:
        """Hold *argv* to run, the seconds to wait, where to run it and its input."""
        if not argv:
            msg = "a command line needs an executable"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._argv = tuple(argv)
        self._timeout = timeout
        self._cwd = cwd
        self._stdin = stdin
        return self

    def capture_bytes(self) -> subprocess.CompletedProcess[bytes]:
        """Run it and return its exit status and raw stdout and stderr bytes."""
        return subprocess.run(
            self._argv,
            capture_output=True,
            check=False,
            cwd=self._cwd,
            timeout=self._timeout,
        )

    def capture_text(self) -> subprocess.CompletedProcess[str]:
        """Run it and return its exit status and decoded stdout and stderr."""
        return subprocess.run(
            self._argv,
            input=self._stdin,
            capture_output=True,
            text=True,
            check=False,
            cwd=self._cwd,
            timeout=self._timeout,
        )

    def capture_merged_text(self) -> subprocess.CompletedProcess[str]:
        """Run it and return its exit status and stdout with stderr folded in."""
        return subprocess.run(
            self._argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            cwd=self._cwd,
            timeout=self._timeout,
        )

    def require_text(self) -> str:
        """Run it and return its stdout, raising when it exits non-zero.

        Raises:
            subprocess.CalledProcessError: The program exited non-zero.
            subprocess.TimeoutExpired: It did not finish within the timeout.
            OSError: The program is missing or cannot be run.
        """
        return subprocess.run(
            self._argv,
            input=self._stdin,
            capture_output=True,
            text=True,
            check=True,
            cwd=self._cwd,
            timeout=self._timeout,
        ).stdout
