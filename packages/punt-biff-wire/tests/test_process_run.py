"""Tests for biff.wire.process_run."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from biff.wire.process_run import ProcessRun


def test_capture_text_returns_decoded_output_and_status() -> None:
    done = ProcessRun([sys.executable, "-c", "print('hi')"], timeout=10).capture_text()
    assert (done.returncode, done.stdout.strip()) == (0, "hi")


def test_capture_bytes_returns_raw_output_and_a_failing_status() -> None:
    code = "import sys; sys.stdout.buffer.write(b'\\xff'); sys.exit(3)"
    done = ProcessRun([sys.executable, "-c", code], timeout=10).capture_bytes()
    assert (done.returncode, done.stdout) == (3, b"\xff")


def test_an_empty_command_line_is_refused() -> None:
    with pytest.raises(ValueError, match="executable"):
        ProcessRun([], timeout=1)


def test_stdin_reaches_the_program_and_the_working_directory_applies(
    tmp_path: Path,
) -> None:
    code = "import os, sys; print(sys.stdin.read() + os.getcwd())"
    done = ProcessRun(
        [sys.executable, "-c", code], timeout=10, cwd=tmp_path, stdin="in:"
    ).capture_text()
    assert done.stdout.strip() == f"in:{tmp_path.resolve()}"


def test_require_text_returns_stdout_of_a_successful_run() -> None:
    out = ProcessRun([sys.executable, "-c", "print('ok')"], timeout=10).require_text()
    assert out.strip() == "ok"


def test_require_text_raises_on_a_non_zero_exit() -> None:
    with pytest.raises(subprocess.CalledProcessError):
        ProcessRun(
            [sys.executable, "-c", "raise SystemExit(2)"], timeout=10
        ).require_text()


def test_capture_merged_text_folds_stderr_into_stdout() -> None:
    code = "import sys; print('out'); print('err', file=sys.stderr)"
    done = ProcessRun([sys.executable, "-c", code], timeout=10).capture_merged_text()
    assert sorted(done.stdout.split()) == ["err", "out"]


def test_exit_status_returns_the_status_of_a_run_on_the_terminal() -> None:
    assert (
        ProcessRun(
            [sys.executable, "-c", "raise SystemExit(4)"], timeout=None
        ).exit_status()
        == 4
    )


def test_spawn_detached_starts_a_process_in_its_own_session() -> None:
    child = ProcessRun([sys.executable, "-c", "pass"], timeout=None).spawn_detached()
    assert child.wait(timeout=10) == 0


def test_env_replaces_the_inherited_environment() -> None:
    code = "import os; print(os.environ.get('PROCESS_RUN_PROBE'))"
    done = ProcessRun(
        [sys.executable, "-c", code], timeout=10, env={"PROCESS_RUN_PROBE": "seen"}
    ).capture_text()
    assert done.stdout.strip() == "seen"


def test_exit_status_honours_the_timeout() -> None:
    with pytest.raises(subprocess.TimeoutExpired):
        ProcessRun(
            [sys.executable, "-c", "import time; time.sleep(5)"], timeout=0.2
        ).exit_status()


def test_capture_bytes_feeds_stdin() -> None:
    code = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"
    done = ProcessRun(
        [sys.executable, "-c", code], timeout=10, stdin="abc"
    ).capture_bytes()
    assert done.stdout == b"abc"
