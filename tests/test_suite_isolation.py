"""The default suite starts no real ``biffd``, and notices when something does."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

import psutil
import pytest

from biff.client.host_link import HostLink
from biff.client.identity import ClientIdentity
from biff.wire.run_dir import RunDir
from tests._biffd_guard import BiffdGuard
from tests._unused import unused

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


_IDLE = "import time; time.sleep(60)"


def _daemon() -> subprocess.Popen[bytes]:
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", _IDLE, "daemon", "serve", "--port", "0"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _orphan(env: dict[str, str] | None) -> int:
    """Start a daemon through a middle process that exits, and return its pid.

    *env* is the middle process's whole environment; ``None`` inherits ours.
    """
    spawn = (
        "import subprocess, sys; "
        f"p = subprocess.Popen([sys.executable, '-c', {_IDLE!r}, 'daemon', 'serve'], "
        "start_new_session=True, stdin=subprocess.DEVNULL, "
        "stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL); print(p.pid)"
    )
    out = subprocess.run(  # noqa: S603
        [sys.executable, "-c", spawn],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return int(out.stdout)


def _kill(pid: int) -> None:
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


def test_a_test_starts_with_no_biffd_child(biffd_guard: BiffdGuard) -> None:
    # A failure names each leftover daemon's age and command line, its source.
    assert [BiffdGuard.describe(p) for p in biffd_guard.scan().biffd] == []


def test_the_guard_sees_a_biffd_the_test_started(biffd_guard: BiffdGuard) -> None:
    proc = _daemon()
    try:
        assert [p.pid for p in biffd_guard.scan().biffd] == [proc.pid]
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_the_guard_sees_a_biffd_whose_parent_has_exited(
    biffd_guard: BiffdGuard,
) -> None:
    orphan = _orphan(None)
    try:
        assert orphan in [p.pid for p in biffd_guard.scan().biffd]
    finally:
        _kill(orphan)


def test_the_guard_sees_an_orphan_started_with_a_scrubbed_environment(
    biffd_guard: BiffdGuard, tmp_path: Path
) -> None:
    """``StdioTransport`` gives a child only the variables it names, so the run's
    token is gone; the home under the run's temporary directory still says whose."""
    orphan = _orphan({"HOME": str(tmp_path), "PATH": os.environ["PATH"]})
    try:
        assert orphan in [p.pid for p in biffd_guard.scan().biffd]
    finally:
        _kill(orphan)


def test_the_guard_leaves_another_users_biffd_alone(
    biffd_guard: BiffdGuard,
) -> None:
    orphan = _orphan({"HOME": "/nonexistent-home", "PATH": os.environ["PATH"]})
    try:
        assert orphan not in [p.pid for p in biffd_guard.scan().biffd]
    finally:
        _kill(orphan)


def test_reaping_reports_and_kills_what_the_run_left(biffd_guard: BiffdGuard) -> None:
    proc = _daemon()

    report = biffd_guard.reap()
    proc.wait(timeout=10)

    assert f"pid {proc.pid}," in report
    assert "s old, started as:" in report
    assert "daemon serve" in report
    assert proc.returncode is not None


def test_reaping_with_nothing_left_reports_nothing(biffd_guard: BiffdGuard) -> None:
    assert biffd_guard.reap() == ""


@pytest.fixture
def idle_child() -> Iterator[subprocess.Popen[bytes]]:
    """A child process that only waits, killed when the test ends."""
    proc = subprocess.Popen([sys.executable, "-c", _IDLE])  # noqa: S603
    try:
        yield proc
    finally:
        proc.kill()
        proc.wait(timeout=10)


def test_a_descendant_that_cannot_be_inspected_is_reported(
    biffd_guard: BiffdGuard,
    monkeypatch: pytest.MonkeyPatch,
    idle_child: subprocess.Popen[bytes],
) -> None:
    proc = idle_child
    real = psutil.Process.cmdline

    def deny(self: psutil.Process) -> list[str]:
        if self.pid == proc.pid:
            raise psutil.AccessDenied(self.pid)
        return real(self)

    monkeypatch.setattr(psutil.Process, "cmdline", deny)
    assert proc.pid in biffd_guard.scan().unreadable


def test_a_process_whose_arguments_macos_refuses_is_unreadable(
    biffd_guard: BiffdGuard,
    monkeypatch: pytest.MonkeyPatch,
    idle_child: subprocess.Popen[bytes],
) -> None:
    """psutil on macOS can raise SystemError over PermissionError, not AccessDenied.

    A process that refuses ``KERN_PROCARGS2`` mid-scan surfaces that way; the
    scan must count it as unreadable rather than end the run's cleanup.
    """
    proc = idle_child
    real = psutil.Process.cmdline

    def refuse(self: psutil.Process) -> list[str]:
        if self.pid == proc.pid:
            denied = PermissionError(13, "force permission denied")
            msg = "proc_cmdline returned a result with an exception set"
            raise SystemError(msg) from denied
        return real(self)

    monkeypatch.setattr(psutil.Process, "cmdline", refuse)
    assert proc.pid in biffd_guard.scan().unreadable


def _macos_refusal() -> SystemError:
    """The error psutil on macOS raises for a refused ``KERN_PROCARGS2``."""
    denied = PermissionError(13, "force permission denied")
    refused = SystemError("proc_cmdline returned a result with an exception set")
    refused.__cause__ = denied
    return refused


def test_a_daemon_whose_arguments_macos_refuses_is_still_described(
    biffd_guard: BiffdGuard,
    monkeypatch: pytest.MonkeyPatch,
    idle_child: subprocess.Popen[bytes],
) -> None:
    """The reap report describes a daemon whose command line became unreadable."""
    proc = idle_child

    def refuse(_self: psutil.Process) -> list[str]:
        raise _macos_refusal()

    monkeypatch.setattr(psutil.Process, "cmdline", refuse)
    assert str(proc.pid) in biffd_guard.describe(psutil.Process(proc.pid))


def test_a_daemon_whose_environment_macos_refuses_is_not_the_runs(
    biffd_guard: BiffdGuard,
    monkeypatch: pytest.MonkeyPatch,
    idle_child: subprocess.Popen[bytes],
) -> None:
    """A biffd outside this process whose environment is refused is not claimed."""
    proc = idle_child
    real = psutil.Process.cmdline

    def as_biffd(self: psutil.Process) -> list[str]:
        return ["biffd"] if self.pid == proc.pid else real(self)

    def refuse(_self: psutil.Process) -> dict[str, str]:
        raise _macos_refusal()

    def childless(_self: psutil.Process, *, recursive: bool) -> list[psutil.Process]:
        unused(recursive)
        return []

    monkeypatch.setattr(psutil.Process, "cmdline", as_biffd)
    monkeypatch.setattr(psutil.Process, "environ", refuse)
    monkeypatch.setattr(psutil.Process, "children", childless)
    assert proc.pid not in {daemon.pid for daemon in biffd_guard.scan().biffd}


@pytest.mark.parametrize(
    ("cmdline", "expected"),
    [
        (["biffd"], True),
        (["/usr/bin/biffd", "--port", "0"], True),
        (["/usr/bin/python3", "/usr/local/bin/biffd"], True),
        (["python", "-m", "biff", "daemon", "serve", "--port", "0"], True),
        (["python", "-c", "x", "daemon", "serve"], True),
        (["python", "-m", "biff", "daemon", "status"], False),
        (["vim", "daemon.py"], False),
        (["python", "biffd_notes.txt"], False),
        ([], False),
    ],
)
def test_what_counts_as_a_biffd(
    biffd_guard: BiffdGuard, cmdline: list[str], *, expected: bool
) -> None:
    assert biffd_guard.is_biffd(cmdline) is expected


async def test_a_client_that_would_start_biffd_only_reaches_a_running_one(
    tmp_path: Path, biffd_guard: BiffdGuard
) -> None:
    connector = HostLink.connector(RunDir(tmp_path / "run"))
    identity = ClientIdentity(client="hook", session_id="s1", cwd=str(tmp_path))

    with pytest.raises(ConnectionError):
        await connector.connect(identity)

    assert biffd_guard.scan().biffd == ()
