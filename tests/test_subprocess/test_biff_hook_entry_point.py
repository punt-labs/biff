"""Exercise the Python hook runtime directly, without a console script."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.subprocess


def _run_unknown_event(home: Path) -> subprocess.CompletedProcess[str]:
    """Run an unknown event with HOME sandboxed."""
    home.mkdir()
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from biff.claude_code._hook_runtime import main; main()",
            "claude-code",
            "no-such-event",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
        env={**os.environ, "HOME": str(home)},
    )


def test_unknown_event_exits_1_with_message(tmp_path: Path) -> None:
    result = _run_unknown_event(tmp_path / "home")
    assert result.returncode == 1
    assert "Unknown claude-code event" in result.stderr


def test_hook_logging_stays_under_the_given_home(tmp_path: Path) -> None:
    """The hook writes its durable logs under HOME, so the test must sandbox it."""
    home = tmp_path / "home"
    _run_unknown_event(home)
    assert any((home / ".punt-labs").rglob("*.log*"))
