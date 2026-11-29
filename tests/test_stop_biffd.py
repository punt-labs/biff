"""A test that started a detached biffd stops it, waits for it, and only its own."""

from __future__ import annotations

import os
import socket
import subprocess
import sys
from typing import TYPE_CHECKING

import psutil
import pytest

from tests._biffd_process import stop_biffd_on_port

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tests._biffd_guard import BiffdGuard

# A daemon that takes its time over a graceful shutdown: it answers SIGTERM by
# working for a while before it exits, as biffd does while it closes its relays.
# It says "ready" once the handler is installed, so a signal never beats it.
_SLOW_TO_STOP = (
    "import signal, sys, time\n"
    "def stop(*_):\n"
    "    time.sleep(1.5)\n"
    "    sys.exit(0)\n"
    "signal.signal(signal.SIGTERM, stop)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)
_IGNORES_SIGTERM = (
    "import signal, time\n"
    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)


@pytest.fixture
def port() -> Iterator[int]:
    """A port the OS gave this test and that stays reserved until it ends.

    Nothing else can be listening on it, so a developer's own biffd never matches.
    """
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        yield int(reserved.getsockname()[1])


def _daemon_on(code: str, port: int) -> subprocess.Popen[bytes]:
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code, "daemon", "serve", "--port", str(port)],
        stdout=subprocess.PIPE,
    )
    assert proc.stdout is not None
    assert proc.stdout.readline() == b"ready\n"
    return proc


def test_stopping_returns_only_once_the_daemon_has_exited(
    biffd_guard: BiffdGuard, port: int
) -> None:
    daemon = _daemon_on(_SLOW_TO_STOP, port)
    try:
        stop_biffd_on_port(biffd_guard, port)
        # Polled, not waited on: the process must already be gone.
        assert daemon.poll() is not None
    finally:
        daemon.kill()
        daemon.wait(timeout=10)


def test_a_daemon_on_another_port_is_left_alone(
    biffd_guard: BiffdGuard, port: int
) -> None:
    with socket.socket() as other_port:
        other_port.bind(("127.0.0.1", 0))
        other = _daemon_on(_SLOW_TO_STOP, int(other_port.getsockname()[1]))
        try:
            stop_biffd_on_port(biffd_guard, port)
            assert other.poll() is None
        finally:
            other.kill()
            other.wait(timeout=10)


def test_a_daemon_that_ignores_sigterm_is_killed(
    biffd_guard: BiffdGuard, port: int
) -> None:
    stubborn = _daemon_on(_IGNORES_SIGTERM, port)
    try:
        stop_biffd_on_port(biffd_guard, port, patience=0.5)
        assert stubborn.poll() is not None
    finally:
        stubborn.kill()
        stubborn.wait(timeout=10)


def _does_nothing(_process: psutil.Process) -> None:
    return None


def test_a_daemon_that_survives_sigkill_is_named(
    biffd_guard: BiffdGuard, port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    stubborn = _daemon_on(_IGNORES_SIGTERM, port)
    try:
        with monkeypatch.context() as patched:
            patched.setattr(psutil.Process, "kill", _does_nothing)
            with pytest.raises(AssertionError, match=f"pid {stubborn.pid},"):
                stop_biffd_on_port(biffd_guard, port, patience=0.3)
    finally:
        stubborn.kill()
        stubborn.wait(timeout=10)


def test_a_daemon_that_does_not_belong_to_the_run_is_never_signalled(
    biffd_guard: BiffdGuard, port: int
) -> None:
    """A developer's own biffd looks the same by name and port: it has another
    home, no token and is nobody's child here."""
    spawn = (
        "import subprocess, sys\n"
        f"code = {_SLOW_TO_STOP!r}\n"
        "p = subprocess.Popen([sys.executable, '-c', code, 'daemon', 'serve',\n"
        f"                      '--port', '{port}'],\n"
        "                     start_new_session=True, stdin=subprocess.DEVNULL,\n"
        "                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)\n"
        "p.stdout.readline()\n"
        "print(p.pid)\n"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", spawn],
        env={"HOME": "/nonexistent-home", "PATH": os.environ["PATH"]},
        capture_output=True,
        text=True,
        check=True,
    )
    outsider = int(out.stdout)
    try:
        stop_biffd_on_port(biffd_guard, port)
        assert psutil.pid_exists(outsider)
        assert psutil.Process(outsider).status() != psutil.STATUS_ZOMBIE
    finally:
        os.kill(outsider, 9)
