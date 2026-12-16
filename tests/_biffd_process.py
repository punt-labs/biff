"""A real ``biffd`` process in a throwaway home, for tiers that spawn one."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, NamedTuple

import psutil

from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from tests._biffd_guard import BiffdGuard

__all__ = ["Biffd", "enabled_repo", "running_biffd", "stop_biffd_on_port"]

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


def stop_biffd_on_port(guard: BiffdGuard, port: int, *, patience: float = 10.0) -> None:
    """Stop the run's own daemons started on *port*; return only once each is gone.

    A daemon the autostart nudge started is detached, so nothing waits on it; a
    bare ``pkill`` returns while it is still closing its relays, and the leak
    guard then finds it.  Only a daemon that belongs to the run is signalled (the
    guard's own test: a descendant, the run's token, or a home under the run's
    temporary directory), so a developer's biffd on the same port is never
    touched.  SIGTERM first, SIGKILL for one that outlasts *patience*.

    Raises:
        AssertionError: A daemon is still alive after SIGKILL and *patience*.
    """
    needle = f"--port {port}"
    victims: list[psutil.Process] = []
    for process in guard.scan().biffd:
        try:
            if needle in " ".join(process.cmdline()):
                victims.append(process)
        except psutil.Error:  # gone before it could be read
            continue
    for process in victims:
        with suppress(psutil.NoSuchProcess):
            process.terminate()
    stragglers = _still_alive(victims, patience)
    for process in stragglers:
        with suppress(psutil.NoSuchProcess):
            process.kill()
    survivors = _still_alive(stragglers, patience)
    if survivors:
        named = "; ".join(guard.describe(p) for p in survivors)
        msg = f"biffd survived SIGKILL: {named}"
        raise AssertionError(msg)


def _still_alive(
    processes: list[psutil.Process], patience: float
) -> list[psutil.Process]:
    """Wait up to *patience* seconds for *processes* to exit; return those that did not.

    The condition is the process itself: gone, or a zombie that only awaits its
    parent.  It is polled, because a detached daemon is nobody's child to wait on.
    """
    deadline = time.monotonic() + patience
    alive = [p for p in processes if _is_alive(p)]
    while alive and time.monotonic() < deadline:
        time.sleep(0.02)
        alive = [p for p in alive if _is_alive(p)]
    return alive


def _is_alive(process: psutil.Process) -> bool:
    try:
        return process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
