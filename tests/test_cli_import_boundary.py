"""Importing one ``biff.server`` module does not load the MCP server.

The CLI's status display lives in ``biff.server``; reading it must not pull in
``biff.server.app``.  The check runs in a fresh interpreter, because this test
process has imported the server already.
"""

from __future__ import annotations

import subprocess
import sys


def test_the_cli_status_display_does_not_load_the_server() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            ("import sys, biff.cli_display; print('biff.server.app' in sys.modules)"),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False"
