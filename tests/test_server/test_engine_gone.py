"""The biff command loads no part of the in-process engine biffd replaced."""

from __future__ import annotations

import subprocess
import sys

_ENGINE = frozenset(
    {
        "biff.server.poller_supervisor",
        "biff.server.wake",
        "biff.server.poller_health",
        "biff.server.hook_activity",
        "biff.server.channel_check_sub",
    }
)


def test_the_biff_command_loads_no_engine_module() -> None:
    # A fresh interpreter: this test process has imported the engine already.
    loaded = subprocess.run(
        [
            sys.executable,
            "-c",
            "import biff.__main__, sys; print('\\n'.join(sys.modules))",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()

    assert sorted(_ENGINE.intersection(loaded)) == []
