"""The claim reminder reaches the model through the real hook scripts.

``post-bash.sh`` and ``post-claim.sh`` invoke the daemon operation via a test proxy in a
temporary git checkout where biff is enabled.  These tests assert on the JSON
the script prints, the bytes Claude Code reads.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.test_plugins.hook_proxy import proxy_path

_HOOKS = Path(__file__).resolve().parents[1] / "plugin" / "hooks"
_LINEAR = "mcp__claude_ai_Linear__save_issue"


def _enabled_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "--quiet", str(repo)], check=True)  # noqa: S603, S607
    marker = repo / ".punt-labs" / "biff"
    marker.mkdir(parents=True)
    (marker / "enabled").write_text("")
    return repo


def _run_script(
    tmp_path: Path, script: str, payload: dict[str, object]
) -> subprocess.CompletedProcess[str]:
    repo = _enabled_repo(tmp_path)
    env = dict(os.environ)
    env["PATH"] = proxy_path(tmp_path)
    env["HOME"] = str(tmp_path)
    return subprocess.run(  # noqa: S603
        [str(_HOOKS / script)],
        cwd=repo,
        env=env,
        input=json.dumps({**payload, "cwd": str(repo)}),
        text=True,
        capture_output=True,
        check=True,
    )


def _context(result: subprocess.CompletedProcess[str]) -> str:
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["hookEventName"] == "PostToolUse"
    return str(output["additionalContext"])


def _linear_payload(event: str) -> dict[str, object]:
    return {
        "hook_event_name": event,
        "tool_name": _LINEAR,
        "tool_input": {"id": "PL-1", "state": "In Progress"},
    }


@pytest.mark.subprocess
def test_post_bash_script_reminds(tmp_path: Path) -> None:
    payload: dict[str, object] = {
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": "bd update probe-otl --claim"},
    }

    context = _context(_run_script(tmp_path, "post-bash.sh", payload))

    assert "You just moved a beads issue to in progress" in context
    assert "/plan <ID>: <title>" in context


@pytest.mark.subprocess
def test_post_claim_script_reminds(tmp_path: Path) -> None:
    context = _context(
        _run_script(tmp_path, "post-claim.sh", _linear_payload("PostToolUse"))
    )

    assert "You just moved a Linear issue to in progress" in context
    assert "/plan <ID>: <title>" in context


@pytest.mark.subprocess
def test_post_claim_script_failure_silent(tmp_path: Path) -> None:
    result = _run_script(
        tmp_path, "post-claim.sh", _linear_payload("PostToolUseFailure")
    )

    assert result.stdout == ""
    assert result.returncode == 0
