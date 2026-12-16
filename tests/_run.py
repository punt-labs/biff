"""Run a child process in a test and hand back its captured text output."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

from biff.wire.process_run import ProcessRun

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from pathlib import Path

__all__ = ["run"]


def run(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin: str | None = None,
    check: bool = True,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``args`` with stdout and stderr captured as text.

    ``check`` defaults to true so a child that fails raises in the test that
    started it. ``stdin`` is fed to the child as its standard input.
    """
    done = ProcessRun(
        args, timeout=timeout, cwd=cwd, stdin=stdin, env=env
    ).capture_text()
    if check:
        done.check_returncode()
    return done
