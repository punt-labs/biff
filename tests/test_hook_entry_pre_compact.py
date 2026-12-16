"""The installed PreCompact hook restores the calling session's plan."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

from biff.client.markers import write_plan_marker
from biff.plugins.claude_code import _hook_entry

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_the_installed_pre_compact_hook_restores_the_sessions_plan(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    payload = {"session_id": "sid-compact", "cwd": str(tmp_path)}
    read_fd, write_fd = os.pipe()
    os.write(write_fd, json.dumps(payload).encode())
    os.close(write_fd)
    stdin = os.fdopen(read_fd)
    monkeypatch.setattr("sys.stdin", stdin)
    with patch("pathlib.Path.home", return_value=tmp_path):
        write_plan_marker(str(tmp_path), "sid-compact", "PL-2118: plan gate fix")
        _hook_entry._dispatch_cc("pre-compact")
    stdin.close()

    context = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert "Current biff plan: PL-2118: plan gate fix" in context["additionalContext"]
