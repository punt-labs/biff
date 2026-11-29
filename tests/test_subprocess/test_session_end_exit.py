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


def _hook(
    biffd: Biffd, repo: Path, extra: dict[str, str]
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BIFF_RELAY_")}
    env |= {"HOME": str(biffd.home), "PUNT_TELEMETRY": "off", **extra}
    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from biff.plugins.claude_code._hook_entry import main; main()",
            "claude-code",
            "session-end",
        ],
        env=env,
        cwd=repo,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    payload = json.dumps({"session_id": "sess-end-1", "cwd": str(repo)})
    out, err = proc.communicate(payload, timeout=60)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out, err)


def test_an_end_is_not_compared_so_other_relay_settings_still_end_a_session(
    biffd: Biffd, repo: Path
) -> None:
    # DES-104: an end resolves no relay and sends no credential, so biffd does not
    # refuse it for settings that differ; a hook in another environment still ends.
    done = _hook(biffd, repo, {})

    assert (done.returncode, "must equal biffd's" in done.stderr) == (0, False)


def test_a_session_end_with_the_same_relay_settings_exits_zero(
    biffd: Biffd, repo: Path
) -> None:
    same = {"BIFF_RELAY_URL": "nats://127.0.0.1:1", "BIFF_RELAY_TOKEN": _TOKEN}

    assert _hook(biffd, repo, same).returncode == 0
