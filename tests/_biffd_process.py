"""A real ``biffd`` process in a throwaway home, for tiers that spawn one."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, NamedTuple

from biff.run_dir import RunDir

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

__all__ = ["Biffd", "enabled_repo", "running_biffd"]

_STARTUP_TIMEOUT = 15.0


class Biffd(NamedTuple):
    """A running ``biff daemon serve`` process and where it keeps its files."""

    run_dir: RunDir
    proc: subprocess.Popen[bytes]
    home: Path


def enabled_repo(parent: Path) -> Path:
    """Return a git repository under *parent* with biff enabled, as `biff enable`."""
    path = parent / "work" / "demo"
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    marker = path / ".punt-labs" / "biff" / "enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text("")
    return path


@contextmanager
def running_biffd(home: Path, environment: Mapping[str, str]) -> Generator[Biffd]:
    """Run ``biff daemon serve`` with *home* as its home until the block ends."""
    env = {**os.environ, "HOME": str(home), "PUNT_TELEMETRY": "off", **environment}
    proc = subprocess.Popen(
        [sys.executable, "-m", "biff", "daemon", "serve", "--port", "0"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    run = RunDir(home / ".punt-labs" / "biff" / "run")
    deadline = time.monotonic() + _STARTUP_TIMEOUT
    try:
        while not run.port_path.exists():
            assert time.monotonic() < deadline, "daemon never wrote its port file"
            time.sleep(0.05)
        yield Biffd(run, proc, home)
    finally:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()  # a hung biffd must not outlive the test
            proc.wait(timeout=10)
