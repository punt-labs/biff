"""PostToolUse handlers: the claim reminder first, then the git hints.

Cases 38 and 53 of ``docs/design/claim-reminder.md`` run the real hook scripts
under a stub ``biff-hook``.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from biff.claude_code import claim_reminder
from biff.claude_code.claim_reminder import PostToolHooks
from tests.test_session_init_hook import _HOOKS, _ran_hook, _repo

_CLAIM: dict[str, object] = {
    "hook_event_name": "PostToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "bd update probe-otl --claim"},
}
_LINEAR_CLAIM: dict[str, object] = {
    "hook_event_name": "PostToolUse",
    "tool_name": "mcp__claude_ai_Linear__save_issue",
    "tool_input": {"id": "PL-1", "state": "In Progress"},
}
_PLAIN: dict[str, object] = {
    "hook_event_name": "PostToolUse",
    "tool_name": "Bash",
    "tool_input": {"command": "git status"},
}


@pytest.fixture
def hints(monkeypatch: pytest.MonkeyPatch) -> dict[str, str | None]:
    """Replace the two git hints with ones that answer from this dict."""
    answers: dict[str, str | None] = {"plan": None, "wall": None}

    def _answer(key: str) -> Callable[[dict[str, object] | None], str | None]:
        def _hint(_data: dict[str, object] | None = None) -> str | None:
            return answers[key]

        return _hint

    monkeypatch.setattr(claim_reminder, "check_plan_hint", _answer("plan"))
    monkeypatch.setattr(claim_reminder, "check_wall_hint", _answer("wall"))
    return answers


def test_bash_puts_the_claim_reminder_before_the_hints(
    hints: dict[str, str | None],
) -> None:
    hints.update(plan="plan hint", wall="wall hint")
    result = PostToolHooks.default().bash(_CLAIM)
    assert result is not None
    assert "beads" in result


def test_bash_falls_back_to_the_plan_hint(hints: dict[str, str | None]) -> None:
    hints.update(plan="plan hint", wall="wall hint")
    assert PostToolHooks.default().bash(_PLAIN) == "plan hint"


def test_bash_falls_back_to_the_wall_hint(hints: dict[str, str | None]) -> None:
    hints.update(wall="wall hint")
    assert PostToolHooks.default().bash(_PLAIN) == "wall hint"


def test_bash_is_silent_without_a_claim_or_hint(hints: dict[str, str | None]) -> None:
    del hints
    assert PostToolHooks.default().bash(_PLAIN) is None


def test_claim_reminds_for_an_issue_tracker_call(hints: dict[str, str | None]) -> None:
    del hints
    result = PostToolHooks.default().claim(_LINEAR_CLAIM)
    assert result is not None
    assert "Linear" in result


def test_claim_does_not_consult_the_git_hints(hints: dict[str, str | None]) -> None:
    hints.update(plan="plan hint", wall="wall hint")
    assert PostToolHooks.default().claim(_PLAIN) is None


def test_post_claim_script_disabled_repo(tmp_path: Path) -> None:
    repo, _ = _repo(tmp_path)
    assert not _ran_hook(tmp_path, repo, "post-claim.sh")


def test_post_claim_script_enabled_repo(tmp_path: Path) -> None:
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")
    assert _ran_hook(tmp_path, repo, "post-claim.sh")


@pytest.mark.parametrize("script", ["post-claim.sh", "post-bash.sh"])
def test_script_passes_on_a_biff_hook_error_without_failing(
    tmp_path: Path, script: str
) -> None:
    """A biff-hook too old to know the event says so; the tool call still succeeds."""
    repo, biff = _repo(tmp_path)
    (biff / "enabled").write_text("")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = bin_dir / "biff-hook"
    stub.write_text(
        "#!/usr/bin/env bash\necho 'Unknown claude-code event: x' >&2\nexit 1\n"
    )
    stub.chmod(0o755)
    env = dict(os.environ)
    env["PATH"] = f"{bin_dir}{os.pathsep}{env['PATH']}"
    env["HOME"] = str(tmp_path)
    done = subprocess.run(  # noqa: S603
        [str(_HOOKS / script)],
        cwd=repo,
        env=env,
        input="{}",
        text=True,
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0
    assert "Unknown claude-code event" in done.stderr
