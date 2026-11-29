"""An unconfigured ``biff mcp`` launch is a client of biffd."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from tests.test_subprocess.conftest import Biffd

pytestmark = pytest.mark.subprocess

_REFUSAL = "cannot be used with the daemon transport"


def _launch(
    biffd: Biffd, repo: Path, transport: str | None
) -> subprocess.CompletedProcess[str]:
    """Run ``biff mcp`` with a relay flag only the in-process server accepts.

    *transport* is ``BIFF_MCP_TRANSPORT``; ``None`` leaves it unset, as the
    plugin's launch does.  Closed standard input ends a server that starts.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "BIFF_MCP_TRANSPORT" and not k.startswith("BIFF_RELAY_")
    }
    env |= {"HOME": str(biffd.home), "PUNT_TELEMETRY": "off"}
    if transport is not None:
        env["BIFF_MCP_TRANSPORT"] = transport
    return subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-m",
            "biff",
            "mcp",
            "--user",
            "kai",
            "--data-dir",
            str(biffd.home / "elsewhere"),
        ],
        env=env,
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize(
    ("transport", "refused"),
    [(None, True), ("daemon", True), ("inprocess", False)],
    ids=["unset", "daemon", "inprocess"],
)
def test_a_launch_with_no_transport_chosen_is_a_daemon_client(
    biffd: Biffd, repo: Path, transport: str | None, refused: bool
) -> None:
    # The in-process server takes --data-dir; the daemon client refuses it, so
    # refusing it with the variable unset shows the default is biffd.
    done = _launch(biffd, repo, transport)

    assert (_REFUSAL in done.stderr, done.returncode != 0) == (refused, refused)
