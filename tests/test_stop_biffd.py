"""A test that started a detached biffd stops it and waits for it to be gone."""

from __future__ import annotations

import subprocess
import sys

import psutil

from tests._biffd_process import stop_biffd_on_port

# A daemon that takes its time over a graceful shutdown: it answers SIGTERM by
# working for a while before it exits, as biffd does while it closes its relays.
_SLOW_TO_STOP = (
    "import signal, sys, time\n"
    "def stop(*_):\n"
    "    time.sleep(1.5)\n"
    "    sys.exit(0)\n"
    "signal.signal(signal.SIGTERM, stop)\n"
    "time.sleep(60)\n"
)


_IGNORES_SIGTERM = (
    "import signal, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "time.sleep(60)\n"
)


def _daemon_on(port: int) -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", _SLOW_TO_STOP, "biffd", "--port", str(port)]
    )


def test_stopping_returns_only_once_the_daemon_has_exited() -> None:
    daemon = _daemon_on(45678)
    try:
        stop_biffd_on_port(45678)
        # Polled, not waited on: the process must already be gone.
        assert daemon.poll() is not None
    finally:
        daemon.kill()
        daemon.wait(timeout=10)


def test_a_daemon_on_another_port_is_left_alone() -> None:
    other = _daemon_on(45679)
    try:
        stop_biffd_on_port(45678)
        assert psutil.pid_exists(other.pid) and other.poll() is None
    finally:
        other.kill()
        other.wait(timeout=10)


def test_a_daemon_that_ignores_sigterm_is_killed() -> None:
    stubborn = subprocess.Popen(  # noqa: S603
        [
            sys.executable,
            "-c",
            _IGNORES_SIGTERM,
            "biffd",
            "--port",
            "45680",
        ]
    )
    try:
        stop_biffd_on_port(45680, patience=0.5)
        assert stubborn.poll() is not None
    finally:
        stubborn.kill()
        stubborn.wait(timeout=10)
