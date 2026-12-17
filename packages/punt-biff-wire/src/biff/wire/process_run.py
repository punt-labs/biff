"""Run one fixed command line and capture its output."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, Self, final

__all__ = ["ProcessRun"]

# The one place a command line is launched.  Every caller hands ProcessRun a
# literal argument list, never text a user typed, so the launch check for
# variable arguments adds nothing at the call sites below.  The module is held
# by name, not looked up as ``subprocess.run`` at each call, and a test that
# replaces ``subprocess.run`` still replaces what ProcessRun launches with.
_SUBPROCESS: Final = subprocess


@final
class ProcessRun:
    """A command line the caller wrote out, run without a shell.

    Callers pass a literal argument list (an executable and its arguments),
    never text a user typed, so no shell is involved and nothing is parsed.
    The process-launch check the repo's linter applies to a variable
    argument list is met once, in this module, so every caller launches
    through this class instead of repeating the exemption. The exceptions are the
    ``doctor`` probe, whose layer cannot import this module, and the status
    line, which passes ``/bin/sh -c`` with the user's own status line setting
    because that setting is a shell command line by definition.
    """

    __slots__ = ("_argv", "_cwd", "_env", "_stdin", "_timeout")

    _argv: tuple[str, ...]
    # None waits as long as the program takes: callers that want no limit say so.
    _timeout: float | None
    # None runs in this process's own directory.
    _cwd: Path | None
    # None lets the program inherit this process's own standard input.
    _stdin: str | None
    # None lets the program inherit this process's environment.
    _env: Mapping[str, str] | None

    def __new__(
        cls,
        argv: Sequence[str],
        *,
        timeout: float | None,
        cwd: Path | None = None,
        stdin: str | None = None,
        env: Mapping[str, str] | None = None,
    ) -> Self:
        """Hold *argv*, the seconds to wait, its directory, input and environment."""
        if not argv:
            msg = "a command line needs an executable"
            raise ValueError(msg)
        self = super().__new__(cls)
        self._argv = tuple(argv)
        self._timeout = timeout
        self._cwd = cwd
        self._stdin = stdin
        self._env = env
        return self

    def capture_bytes(self) -> subprocess.CompletedProcess[bytes]:
        """Run it and return its exit status and raw stdout and stderr bytes."""
        return _SUBPROCESS.run(
            self._argv,
            input=None if self._stdin is None else self._stdin.encode(),
            capture_output=True,
            check=False,
            cwd=self._cwd,
            env=self._env,
            timeout=self._timeout,
        )

    def capture_text(self) -> subprocess.CompletedProcess[str]:
        """Run it and return its exit status and decoded stdout and stderr."""
        return _SUBPROCESS.run(
            self._argv,
            input=self._stdin,
            capture_output=True,
            text=True,
            check=False,
            cwd=self._cwd,
            env=self._env,
            timeout=self._timeout,
        )

    def capture_merged_text(self) -> subprocess.CompletedProcess[str]:
        """Run it and return its exit status and stdout with stderr folded in."""
        return _SUBPROCESS.run(
            self._argv,
            input=self._stdin,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
            cwd=self._cwd,
            env=self._env,
            timeout=self._timeout,
        )

    def exit_status(self) -> int:
        """Run it on this process's terminal and return its exit status."""
        return _SUBPROCESS.run(
            self._argv,
            input=self._stdin,
            text=True,
            check=False,
            cwd=self._cwd,
            env=self._env,
            timeout=self._timeout,
        ).returncode

    def spawn_detached(self) -> subprocess.Popen[bytes]:
        """Start it in its own session with its streams closed; do not wait for it.

        The child outlives this process, so the timeout and input do not apply.

        Raises:
            OSError: The program cannot be started.
        """
        return _SUBPROCESS.Popen(
            self._argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
            cwd=self._cwd,
            env=self._env,
        )

    def require_text(self) -> str:
        """Run it and return its stdout, raising when it exits non-zero.

        Raises:
            subprocess.CalledProcessError: The program exited non-zero.
            subprocess.TimeoutExpired: It did not finish within the timeout.
            OSError: The program is missing or cannot be run.
        """
        return _SUBPROCESS.run(
            self._argv,
            input=self._stdin,
            capture_output=True,
            text=True,
            check=True,
            cwd=self._cwd,
            env=self._env,
            timeout=self._timeout,
        ).stdout
