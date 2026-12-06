"""Importing one ``biff.server`` module does not load the session engine.

The CLI's status display lives in ``biff.server``; reading it must not pull in
``biff.server.app`` and the relay engine behind it.  The check runs in a fresh
interpreter, because this test process has imported the engine already.
"""

from __future__ import annotations

import subprocess
import sys


def test_the_cli_status_display_does_not_load_the_engine() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, biff.cli_display; "
                "print(*[m for m in ('biff.server.app', "
                "'biff.server.poller_supervisor', 'biff.server.wake') "
                "if m in sys.modules])"
            ),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "", f"biff.cli_display loaded: {result.stdout}"
