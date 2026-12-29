"""The real ``biff session`` verbs run against a real daemon process."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path


pytestmark = pytest.mark.subprocess

_TIMEOUT = 30


def _biff(
    repo: Path, home: Path, *args: str, user: str = "kai"
) -> tuple[int, str, str]:
    """Run biff for *user* in *repo*; return its status, stdout, stderr."""
    env = {**os.environ, "HOME": str(home), "PUNT_TELEMETRY": "off"}
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-m", "biff", "--user", user, *args],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    out, err = proc.communicate(timeout=_TIMEOUT)
    return proc.returncode, out, err


@pytest.mark.usefixtures("run_dir")
def test_a_session_is_made_listed_and_ended_through_the_daemon(
    repo: Path, tmp_path: Path
) -> None:
    made = _biff(repo, tmp_path, "session", "new", "--tty", "main")
    listed = _biff(repo, tmp_path, "session", "ls")
    ended = _biff(repo, tmp_path, "session", "end", "main")
    after = _biff(repo, tmp_path, "session", "ls", "--all")
    assert made == (0, "main\n", "")
    assert "main" in listed[1]
    assert ended[:2] == (0, "ended main\n")
    assert "ended" in after[1]


@pytest.mark.usefixtures("run_dir")
def test_register_agent_after_status_without_restarting_daemon(
    repo: Path, tmp_path: Path
) -> None:
    status = _biff(repo, tmp_path, "status", user="pi")
    assert status[0] == 0, status
    identity = repo / ".punt-labs/ethos/identities/pi.yaml"
    identity.parent.mkdir(parents=True, exist_ok=True)
    identity.write_text("name: Pi\nhandle: pi\nkind: agent\n")
    allocated = _biff(
        repo, tmp_path, "--json", "session", "allocate", "--key", "a" * 32, user="pi"
    )
    assert allocated[0] == 0, allocated
    assert json.loads(allocated[1])["user"] == "pi"


@pytest.mark.usefixtures("run_dir")
def test_an_unknown_session_name_exits_one_on_stderr(
    repo: Path, tmp_path: Path
) -> None:
    result = _biff(repo, tmp_path, "session", "use", "nope")
    assert result == (1, "", "Error: unknown session: nope\n")
