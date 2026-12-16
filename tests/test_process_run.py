"""Tests for biff.process_run."""

from __future__ import annotations

import sys

import pytest

from biff.process_run import ProcessRun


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
