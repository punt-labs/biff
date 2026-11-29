"""The installed SessionEnd hook ends a saved daemon session in a disabled checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, patch

import pytest

from biff.plugins.claude_code import _hook_entry

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize("enabled", [False, True], ids=["disabled", "enabled"])
def test_the_installed_session_end_hook_ends_the_saved_daemon_session(
    enabled: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BIFF_MCP_TRANSPORT", "daemon")
    data = {"session_id": "old-session"}
    handle = tmp_path / ".punt-labs/biff/sessions/old-session/handle"
    handle.parent.mkdir(parents=True)
    handle.write_text("old")
    client = AsyncMock()
    with (
        patch("pathlib.Path.home", return_value=tmp_path),
        patch("biff.plugins.claude_code.hook._is_biff_enabled", return_value=enabled),
        patch("biff.plugins.claude_code.hook._read_hook_input", return_value=data),
        patch("biff.client.host.DaemonClient.connect", return_value=client) as connect,
        patch("biff.plugins.claude_code.hook.handle_session_end") as regular_end,
    ):
        _hook_entry._dispatch_cc("session-end")

    assert (regular_end.called, connect.await_count) == (enabled, int(not enabled))
    if not enabled:
        client.request.assert_awaited_once_with("end")
        assert not handle.exists()
