"""The test helper that runs a child process raises on failure only when asked."""

from __future__ import annotations

import subprocess
import sys

import pytest

from tests._run import run


def test_captures_text_and_feeds_stdin() -> None:
    done = run(
        [sys.executable, "-c", "import sys; print(sys.stdin.read())"], stdin="hi"
    )
    assert done.stdout.strip() == "hi"


def test_failure_raises_by_default() -> None:
    with pytest.raises(subprocess.CalledProcessError):
        run([sys.executable, "-c", "raise SystemExit(3)"])


def test_failure_is_returned_when_unchecked() -> None:
    done = run([sys.executable, "-c", "raise SystemExit(3)"], check=False)
    assert done.returncode == 3
