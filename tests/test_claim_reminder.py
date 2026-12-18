"""Claim reminder: which tool calls tell an agent to set its plan.

Case numbers refer to the table in ``docs/design/claim-reminder.md``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import cast

import pytest

from biff.claude_code.bd_command import BdCommand
from biff.claude_code.claim_reminder import ClaimReminder, HookScript

_HOOKS_JSON = Path(__file__).resolve().parents[1] / "plugin" / "hooks" / "hooks.json"

_LINEAR = "mcp__claude_ai_Linear__save_issue"
_JIRA = "mcp__claude_ai_Atlassian__transitionJiraIssue"
_LINEAR_NAMES = [
    "mcp__claude_ai_Linear__save_issue",
    "mcp__plugin_engineering_linear__save_issue",
    "mcp__linear__save_issue",
    "mcp__linear-server__save_issue",
]
_JIRA_NAMES = [
    "mcp__claude_ai_Atlassian__transitionJiraIssue",
    "mcp__plugin_engineering_atlassian__transitionJiraIssue",
    "mcp__atlassian__transitionJiraIssue",
]


def _payload(
    tool: str, tool_input: object, event: str | None = "PostToolUse"
) -> dict[str, object]:
    data: dict[str, object] = {"tool_name": tool, "tool_input": tool_input}
    if event is not None:
        data["hook_event_name"] = event
    return data


def _bash(command: str) -> dict[str, object]:
    return _payload("Bash", {"command": command})


def _reminder(data: dict[str, object]) -> str | None:
    return ClaimReminder.default().reminder_for(data)


def _says(reminder: str | None, tracker: str, title_from: str) -> bool:
    return reminder is not None and tracker in reminder and title_from in reminder


def _beads(command: str) -> bool:
    return _says(_reminder(_bash(command)), "beads", "bd show")


# -- Rows 1-9: beads claims ---------------------------------------------------


def test_bd_claim_flag() -> None:
    assert _beads("bd update probe-otl --claim")


def test_bd_status_space() -> None:
    assert _beads("bd update probe-otl --status in_progress")


def test_bd_status_equals() -> None:
    assert _beads("bd update probe-otl --status=in_progress")


def test_bd_status_short() -> None:
    assert _beads("bd update probe-otl -s in_progress")


def test_bd_status_quoted() -> None:
    assert _beads('bd update probe-otl --status "in_progress"')


def test_bd_global_flags_and_two_ids() -> None:
    assert _beads("bd --db p --sandbox update a b --claim")


def test_bd_after_cd() -> None:
    assert _beads("cd /x && bd update probe-otl --claim")


def test_bd_by_path() -> None:
    command = "/usr/local/bin/bd update probe-otl --claim"
    assert _beads(command)


def test_bd_with_env_prefix() -> None:
    assert _beads("BEADS_DB=x bd update probe-otl --claim")


# -- Row 10: a masked failure still arrives as PostToolUse --------------------


@pytest.mark.parametrize(
    "command",
    [
        "bd update x --claim || true",
        "bd update x --claim | tail -1",
        "bd update x --claim; echo done",
    ],
)
def test_bd_masked_failure_reminds(command: str) -> None:
    assert _beads(command)


# -- Rows 41-49: shell forms that still run ``bd update`` ---------------------


@pytest.mark.parametrize(
    "command",
    [
        "sleep 1 & bd update x --claim",
        "(bd update x --claim)",
        "echo $(bd update x --claim)",
        "echo `bd update x --claim`",
        "if true; then bd update x --claim; fi",
        "sudo bd update x --claim",
        "bd update x --claim  # it's mine",
        "bd update x -s=in_progress",
        "bd update x -sin_progress",
    ],
)
def test_bd_claim_in_other_shell_forms(command: str) -> None:
    assert _beads(command)


# -- Rows 50-51: text that looks like a claim but is not one -----------------


def test_bd_claim_inside_a_comment() -> None:
    assert _reminder(_bash("git log  # ; bd update x --claim")) is None


def test_bd_claim_text_in_a_heredoc() -> None:
    command = "cat <<'EOF' > notes.md\nbd update x --claim\nEOF"
    assert _reminder(_bash(command)) is None


def test_bd_claim_flag_after_a_comment_mark() -> None:
    assert _reminder(_bash("bd update x --title foo # --claim")) is None


def test_bd_claim_as_an_if_condition() -> None:
    assert _beads("if bd update x --status in_progress; then echo done; fi")


def test_bd_last_status_flag_wins() -> None:
    command = "bd update x --status in_progress --status open"
    assert _reminder(_bash(command)) is None


# -- Rows 11-21: beads, silent ------------------------------------------------


def test_bd_other_status() -> None:
    assert _reminder(_bash("bd update probe-otl --status closed")) is None


def test_bd_claim_in_later_segment_text() -> None:
    assert _reminder(_bash("bd update probe-otl --title t && echo --claim")) is None


def test_bd_claim_inside_commit_message() -> None:
    assert _reminder(_bash('git commit -m "bd update x --claim"')) is None


def test_bd_claim_inside_grep_pattern() -> None:
    assert _reminder(_bash('grep "bd update.*--claim" notes.md')) is None


def test_bd_claim_inside_flag_value() -> None:
    assert _reminder(_bash('bd update x --notes "try --claim"')) is None


def test_bd_list_in_progress() -> None:
    assert _reminder(_bash("bd list --status=in_progress")) is None


def test_unbalanced_quote_segment_skipped() -> None:
    assert _reminder(_bash('echo "unterminated; bd update x --claim')) is None


def test_unrelated_command() -> None:
    assert _reminder(_bash("git status")) is None


def test_command_missing() -> None:
    assert _reminder(_payload("Bash", {})) is None


def test_command_not_string() -> None:
    assert _reminder(_payload("Bash", {"command": 3})) is None


def test_tool_input_not_dict() -> None:
    assert _reminder(_payload("Bash", "bd update x --claim")) is None


def test_bd_command_claims_is_false_for_an_empty_command() -> None:
    assert BdCommand("").claims() is False


# -- Rows 22-30: Linear -------------------------------------------------------


def test_linear_in_progress_name() -> None:
    data = _payload(_LINEAR, {"id": "PL-1", "state": "In Progress"})
    assert _says(_reminder(data), "Linear", "get_issue")


def test_linear_started_type() -> None:
    data = _payload(_LINEAR_NAMES[1], {"id": "PL-1", "state": "started"})
    assert _says(_reminder(data), "Linear", "get_issue")


def test_linear_padded_lowercase() -> None:
    data = _payload(_LINEAR_NAMES[3], {"id": "PL-1", "state": " in progress "})
    assert _says(_reminder(data), "Linear", "get_issue")


def test_linear_create_in_progress() -> None:
    data = _payload(
        _LINEAR_NAMES[2], {"team": "PL", "title": "t", "state": "In_Progress"}
    )
    assert _says(_reminder(data), "Linear", "get_issue")


@pytest.mark.parametrize(
    "state",
    [
        "Done",
        "Todo",
        "In Review",
        "Doing",
        "progressive",
        "3f2b8c1e-0d4a-4b7e-9a51-6c2d8e4f1a90",
    ],
)
def test_linear_other_states(state: str) -> None:
    assert _reminder(_payload(_LINEAR, {"id": "PL-1", "state": state})) is None


def test_linear_no_state() -> None:
    assert _reminder(_payload(_LINEAR, {"id": "PL-1", "title": "t"})) is None


def test_linear_state_not_string() -> None:
    assert _reminder(_payload(_LINEAR, {"id": "PL-1", "state": 3})) is None


def test_linear_other_tool() -> None:
    data = _payload("mcp__claude_ai_Linear__get_issue", {"id": "PL-1"})
    assert _reminder(data) is None


def test_save_issue_on_other_server() -> None:
    data = _payload("mcp__notion__save_issue", {"state": "In Progress"})
    assert _reminder(data) is None


# -- Rows 31-33: Jira and GitHub ----------------------------------------------


@pytest.mark.parametrize("tool", _JIRA_NAMES)
@pytest.mark.parametrize(
    "tool_input", [{"issueIdOrKey": "KEY-1", "transition": {"id": "21"}}, {}]
)
def test_jira_transition(tool: str, tool_input: object) -> None:
    reminder = _reminder(_payload(tool, tool_input))
    assert _says(reminder, "Jira", "getJiraIssue")
    assert reminder is not None
    assert "If it is now in progress" in reminder


def test_jira_other_tool() -> None:
    data = _payload("mcp__claude_ai_Atlassian__editJiraIssue", {"fields": {}})
    assert _reminder(data) is None


def test_github_issue_tool() -> None:
    data = _payload("mcp__github__update_issue", {"state": "open"})
    assert _reminder(data) is None


# -- Row 34: only a PostToolUse event reminds ---------------------------------

_CLAIMS = [
    ("Bash", {"command": "bd update probe-otl --claim"}),
    (_LINEAR, {"id": "PL-1", "state": "In Progress"}),
    (_JIRA, {"issueIdOrKey": "KEY-1", "transition": {"id": "21"}}),
]


@pytest.mark.parametrize("event", ["PostToolUseFailure", "PreToolUse", None])
@pytest.mark.parametrize(("tool", "tool_input"), _CLAIMS)
def test_wrong_or_missing_event(
    event: str | None, tool: str, tool_input: dict[str, object]
) -> None:
    assert _reminder(_payload(tool, tool_input, event)) is None


# -- Rows 39-40: hooks.json ---------------------------------------------------


def _post_tool_use_entries(event: str) -> list[dict[str, object]]:
    hooks = json.loads(_HOOKS_JSON.read_text())["hooks"]
    return list(hooks.get(event, []))


def _commands(entry: dict[str, object]) -> list[str]:
    hooks = cast("list[dict[str, str]]", entry["hooks"])
    return [h["command"] for h in hooks]


def _matcher(script: str) -> str:
    entries = [
        e
        for e in _post_tool_use_entries("PostToolUse")
        if any(c.endswith(f"/{script}") for c in _commands(e))
    ]
    assert len(entries) == 1
    matcher = entries[0]["matcher"]
    assert isinstance(matcher, str)
    return matcher


@pytest.mark.parametrize("script", ["post-bash.sh", "post-claim.sh"])
def test_hooks_json_matcher_equals_each_scripts_rules(script: HookScript) -> None:
    rules = ClaimReminder.default().rules_for(script)
    assert rules
    assert _matcher(script) == "|".join(rule.tool.pattern for rule in rules)


def test_post_bash_matcher_is_only_bash() -> None:
    matcher = _matcher("post-bash.sh")
    assert re.search(matcher, "Bash")
    assert not re.search(matcher, "BashOutput")


def test_hooks_json_matcher_names_the_tracker_tools() -> None:
    matcher = _matcher("post-claim.sh")
    for tool in [*_LINEAR_NAMES, *_JIRA_NAMES]:
        assert re.search(matcher, tool)
    for tool in [
        "mcp__notion__save_issue",
        "mcp__plugin_biff_tty__plan",
        "mcp__github__create_pull_request",
        "Bash",
    ]:
        assert not re.search(matcher, tool)


@pytest.mark.parametrize("script", ["post-claim.sh", "post-bash.sh"])
def test_claim_hooks_not_on_failure_event(script: str) -> None:
    failure = [
        c for e in _post_tool_use_entries("PostToolUseFailure") for c in _commands(e)
    ]
    success = [c for e in _post_tool_use_entries("PostToolUse") for c in _commands(e)]
    assert not any(c.endswith(f"/{script}") for c in failure)
    assert any(c.endswith(f"/{script}") for c in success)
