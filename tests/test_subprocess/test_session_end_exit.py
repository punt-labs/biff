"""The real session-end hook against a real, seeded biffd."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import TYPE_CHECKING, Final

import pytest

if TYPE_CHECKING:
    from pathlib import Path

    from tests.test_subprocess.conftest import Biffd

pytestmark = pytest.mark.subprocess

_TOKEN: Final = "tok-seeded-0123456789"


@pytest.fixture
def biffd_environment() -> dict[str, str]:
    return {"BIFF_RELAY_URL": "nats://127.0.0.1:1", "BIFF_RELAY_TOKEN": _TOKEN}


def run_hook(
    biffd: Biffd,
    repo: Path,
    event: str,
    extra: dict[str, str] | None = None,
    session_id: str = "sess-end-1",
) -> subprocess.CompletedProcess[str]:
    """Run the installed hook entry point for *event* as a real process.

    The transport is the product's default, biffd, whatever the test suite
    pins for its own process: a hook that inherited the pin would never reach
    the daemon these tests start.
    """
    env = {
        k: v
        for k, v in os.environ.items()
        if k != "BIFF_MCP_TRANSPORT" and not k.startswith("BIFF_RELAY_")
    }
    env |= {"HOME": str(biffd.home), "PUNT_TELEMETRY": "off", **(extra or {})}
    proc = subprocess.Popen(  # noqa: S603 - the event is a literal at every call
        [
            sys.executable,
            "-c",
            "from biff.plugins.claude_code._hook_entry import main; main()",
            "claude-code",
            event,
        ],
        env=env,
        cwd=repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    payload = json.dumps({"session_id": session_id, "cwd": str(repo)})
    out, err = proc.communicate(payload, timeout=60)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def test_an_end_is_not_compared_so_other_relay_settings_still_end_a_session(
    biffd: Biffd, repo: Path
) -> None:
    # DES-104: an end resolves no relay and sends no credential, so biffd does not
    # refuse it for settings that differ; a hook in another environment still ends.
    done = run_hook(biffd, repo, "session-end")

    assert (done.returncode, "must equal biffd's" in done.stderr) == (0, False)


def test_a_session_end_with_the_same_relay_settings_exits_zero(
    biffd: Biffd, repo: Path
) -> None:
    same = {"BIFF_RELAY_URL": "nats://127.0.0.1:1", "BIFF_RELAY_TOKEN": _TOKEN}

    assert run_hook(biffd, repo, "session-end", same).returncode == 0
