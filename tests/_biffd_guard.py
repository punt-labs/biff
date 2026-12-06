"""Find the ``biffd`` processes a test run started, even ones outside its tree."""

from __future__ import annotations

import itertools
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

import psutil

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = ["BiffdGuard", "BiffdScan", "token_for_new_run", "with_token"]

TOKEN_VARIABLE: Final = "BIFF_TEST_SESSION_TOKEN"
"""Names this pytest run in the environment of the processes it starts."""


@dataclass(frozen=True, slots=True)
class BiffdScan:
    """The run's daemons, and the descendants whose command line was unreadable."""

    biffd: tuple[psutil.Process, ...]
    unreadable: tuple[int, ...]


@final
class BiffdGuard:
    """Tells which processes on this host are a daemon the run started.

    A daemon a ``biff mcp`` child started outlives that child and leaves the
    process tree, and a child launched with a scrubbed environment loses the run's
    token.  A daemon belongs to the run when it is a descendant, carries the
    token, or keeps its files under a home inside the run's temporary directory.
    A descendant whose command line cannot be read is reported, never assumed
    harmless.
    """

    __slots__ = ("_root", "_token")

    _token: str
    _root: Path

    def __new__(cls, token: str, root: Path) -> Self:
        """Guard the run named by *token* whose temporary files live under *root*."""
        self = super().__new__(cls)
        self._token = token
        self._root = root.resolve()
        return self

    def announce(self) -> None:
        """Put the token in this process's environment, which children inherit."""
        os.environ[TOKEN_VARIABLE] = self._token

    @staticmethod
    def withdraw() -> None:
        """Take the token out of this process's environment."""
        os.environ.pop(TOKEN_VARIABLE, None)

    def scan(self) -> BiffdScan:
        """List the run's daemons and the descendants that could not be read."""
        mine = {child.pid for child in psutil.Process().children(recursive=True)}
        found: list[psutil.Process] = []
        unreadable: list[int] = []
        for process in psutil.process_iter():
            cmdline = self._cmdline(process)
            if cmdline is None:
                if process.pid in mine:
                    unreadable.append(process.pid)
            elif self.is_biffd(cmdline) and (
                process.pid in mine or self._carries_the_run(process)
            ):
                found.append(process)
        return BiffdScan(tuple(found), tuple(unreadable))

    def reap(self) -> str:
        """Kill the run's leftover daemons; report them, or "" when none are left."""
        scan = self.scan()
        report = ""
        for process in scan.biffd:
            report += f"biffd left running by the test run: {self.describe(process)}. "
        if scan.unreadable:
            pids = ", ".join(map(str, scan.unreadable))
            report += f"descendants that could not be inspected: pid {pids}. "
        for process in scan.biffd:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                continue
        return report

    @staticmethod
    def describe(process: psutil.Process) -> str:
        """Name a daemon by pid, age and command line, so a failure shows its source."""
        try:
            age = f"{time.time() - process.create_time():.1f}s old"
            command = " ".join(process.cmdline())[:200]
        except psutil.Error:
            return f"pid {process.pid} (gone before it could be described)"
        except SystemError as exc:
            BiffdGuard._unless_refused(exc)
            return f"pid {process.pid} (its command line could not be read)"
        return f"pid {process.pid}, {age}, started as: {command}"

    @staticmethod
    def is_biffd(cmdline: list[str]) -> bool:
        """Whether *cmdline* is ``biffd`` or its ``biff daemon serve`` spelling."""
        return any(Path(arg).name == "biffd" for arg in cmdline[:3]) or any(
            pair == ("daemon", "serve") for pair in itertools.pairwise(cmdline)
        )

    @staticmethod
    def _cmdline(process: psutil.Process) -> list[str] | None:
        """Return the command line; ``[]`` once gone, ``None`` when unreadable."""
        try:
            return process.cmdline()
        except psutil.NoSuchProcess:
            return []
        except psutil.Error:
            return None
        except SystemError as exc:
            BiffdGuard._unless_refused(exc)
            return None

    @staticmethod
    def _unless_refused(exc: SystemError) -> None:
        """Re-raise *exc* unless it is macOS refusing to show a process.

        psutil on macOS can report a refused ``KERN_PROCARGS2`` (behind both
        ``cmdline()`` and ``environ()``) as a ``SystemError`` over a
        ``PermissionError`` rather than ``AccessDenied``; that process is
        unreadable.  Any other ``SystemError`` is a bug.
        """
        if not isinstance(exc.__cause__, PermissionError):
            raise exc

    def _carries_the_run(self, process: psutil.Process) -> bool:
        try:
            environ = process.environ()
        except psutil.Error:
            return False
        except SystemError as exc:
            self._unless_refused(exc)
            return False
        home = environ.get("HOME", "")
        return environ.get(TOKEN_VARIABLE) == self._token or (
            bool(home) and Path(home).resolve().is_relative_to(self._root)
        )


def with_token(extra: Mapping[str, str]) -> dict[str, str]:
    """Return *extra* plus the run's token, for a child given a scrubbed environment."""
    return {**extra, TOKEN_VARIABLE: os.environ.get(TOKEN_VARIABLE, "")}


def token_for_new_run() -> str:
    """Return a fresh run token."""
    return os.urandom(8).hex()
