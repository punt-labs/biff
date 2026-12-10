"""The installed PreCompact hook restores the calling session's plan."""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING
from unittest.mock import patch

from biff.markers import write_plan_marker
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
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    with patch("pathlib.Path.home", return_value=tmp_path):
        write_plan_marker(str(tmp_path), "sid-compact", "PL-2118: plan gate fix")
        _hook_entry._dispatch_cc("pre-compact")

    context = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert "Current biff plan: PL-2118: plan gate fix" in context["additionalContext"]
