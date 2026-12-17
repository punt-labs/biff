"""The installed ``biff-hook`` reads git hints for the repo the payload names."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from biff.claude_code import _hook_entry


def _no_bash_nudge(data: dict[str, object]) -> str | None:
    del data
    return None


@pytest.mark.parametrize("hint", ["check_plan_hint", "check_wall_hint"])
def test_post_bash_resolves_the_hint_from_the_payload_cwd(
    hint: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload: dict[str, object] = {"cwd": "/elsewhere/worktree", "tool_input": {}}
    seen: list[dict[str, object] | None] = []

    def _spy(data: dict[str, object] | None = None) -> str | None:
        seen.append(data)
        return None

    def _silent(data: dict[str, object] | None = None) -> str | None:
        del data
        return None

    spies: dict[str, Callable[..., str | None]] = {
        "check_plan_hint": _silent,
        "check_wall_hint": _silent,
    }
    spies[hint] = _spy
    monkeypatch.setattr(_hook_entry, "read_hook_input", lambda: payload)
    monkeypatch.setattr(_hook_entry, "is_biff_enabled", lambda: True)
    monkeypatch.setattr(_hook_entry, "handle_post_bash", _no_bash_nudge)
    for name, fn in spies.items():
        monkeypatch.setattr(_hook_entry, name, fn)

    _hook_entry._dispatch_cc("post-bash")

    assert seen == [payload]
    assert capsys.readouterr().out == ""
