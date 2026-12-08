"""``biff mcp`` takes no relay flags: biffd is the only way."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from tests._biffd_process import Biffd

pytestmark = pytest.mark.subprocess


def _run(
    biffd: Biffd,
    repo: Path,
    *args: str,
) -> subprocess.CompletedProcess[str]:
    """Run ``biff mcp --user kai`` with *args*; closed standard input ends a server."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("BIFF_RELAY_")}
    base |= {"HOME": str(biffd.home), "PUNT_TELEMETRY": "off"}
    return subprocess.run(  # noqa: S603
        [sys.executable, "-m", "biff", "mcp", "--user", "kai", *args],
        env=base,
        cwd=repo,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("option", ["--data-dir", "--relay-url"])
def test_a_relay_flag_is_a_usage_error(biffd: Biffd, repo: Path, option: str) -> None:
    done = _run(biffd, repo, option, str(biffd.home / "elsewhere"))

    assert (done.returncode, "No such option" in done.stderr) == (2, True)
