"""``biff-hook claude-code session-end`` exits non-zero when biffd did not end it."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from biff.plugins.claude_code import _hook_entry, hook
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser

if TYPE_CHECKING:
    from pathlib import Path

    from biff.plugins.claude_code.daemon_session_end import EndOutcome


class _Closer:
    _outcome: EndOutcome

    def __init__(self, outcome: EndOutcome) -> None:
        self._outcome = outcome

    async def end(self, data: dict[str, object]) -> EndOutcome:
        return self._outcome


@pytest.fixture(autouse=True)
def _daemon_transport(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BIFF_MCP_TRANSPORT", "daemon")
    monkeypatch.setattr(sys, "argv", ["biff-hook", "claude-code", "session-end"])
    monkeypatch.setattr(hook, "_read_hook_input", lambda: {"session_id": "sess-1"})


def _run(monkeypatch: pytest.MonkeyPatch, outcome: EndOutcome) -> None:
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Closer(outcome))
    _hook_entry.main()


@pytest.mark.parametrize("outcome", ["refused", "uncertain"])
def test_an_end_biffd_did_not_confirm_is_a_non_zero_exit(
    outcome: EndOutcome, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SystemExit) as caught:
        _run(monkeypatch, outcome)

    assert caught.value.code == 1


def test_an_end_biffd_confirmed_is_a_zero_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    _run(monkeypatch, "ended")  # returns; no SystemExit


def test_an_end_left_to_the_sentinel_path_is_a_zero_exit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _run(monkeypatch, "fallback")  # the sentinel cleanup ran; nothing failed
