"""``biff mcp`` has no transport setting and no relay flags: biffd is the only way."""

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

_LOG_WORDS = "biff mcp always uses biffd"


def _run(
    biffd: Biffd,
    repo: Path,
    *args: str,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``biff mcp --user kai`` with *args*; closed standard input ends a server."""
    base = {k: v for k, v in os.environ.items() if not k.startswith("BIFF_RELAY_")}
    base |= {"HOME": str(biffd.home), "PUNT_TELEMETRY": "off", **(env or {})}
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


def _log(biffd: Biffd) -> str:
    return (biffd.home / ".punt-labs" / "biff" / "logs" / "biff.log").read_text()


@pytest.mark.parametrize("option", ["--data-dir", "--relay-url"])
def test_a_relay_flag_is_a_usage_error(biffd: Biffd, repo: Path, option: str) -> None:
    done = _run(biffd, repo, option, str(biffd.home / "elsewhere"))

    assert (done.returncode, "No such option" in done.stderr) == (2, True)


def test_the_transport_variable_is_warned_about_and_ignored(
    biffd: Biffd, repo: Path
) -> None:
    done = _run(biffd, repo, env={"BIFF_MCP_TRANSPORT": "inprocess"})

    assert (done.returncode, _LOG_WORDS in _log(biffd)) == (0, True)


def test_a_repo_that_sets_the_transport_is_warned_about_and_ignored(
    biffd: Biffd, repo: Path
) -> None:
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(
        "mcp:\n  transport: inprocess\n"
    )

    done = _run(biffd, repo)

    assert (done.returncode, _LOG_WORDS in _log(biffd)) == (0, True)
