"""``PermissionChange``: the report a grant or revoke hands back."""

from __future__ import annotations

from biff.plugins.claude_code.permission_change import PermissionChange


def test_lines_name_each_changed_rule_with_the_verb() -> None:
    change = PermissionChange(changed=("A", "B"))
    assert change.lines("added to") == [
        "Permission added to .claude/settings.json: A",
        "Permission added to .claude/settings.json: B",
    ]


def test_lines_name_each_stripped_rule_with_its_own_file() -> None:
    change = PermissionChange(
        stripped=(("settings.json", "A"), ("settings.local.json", "A"))
    )
    assert change.lines("added to") == [
        "Permission removed from .claude/settings.json: A",
        "Permission removed from .claude/settings.local.json: A",
    ]


def test_lines_name_a_rule_left_in_the_tracked_file_and_the_fix() -> None:
    change = PermissionChange(left_in_shared=("A",))
    assert change.lines("added to") == [
        (
            "Permission left in .claude/settings.json: A; "
            "run biff enable --scope project to remove it"
        )
    ]


def test_an_unchanged_file_has_no_lines() -> None:
    assert PermissionChange().lines("added to") == []


def test_a_refusal_has_one_line_and_no_rule_lines() -> None:
    change = PermissionChange.refused("it is a symlink", "settings.local.json")
    assert change.lines("added to") == ["Permissions not changed: it is a symlink"]


def test_a_refusal_carries_its_fix_and_file() -> None:
    change = PermissionChange.refused("bad", "settings.local.json")
    assert (change.fix, change.settings) == (
        "Fix .claude/settings.local.json",
        "settings.local.json",
    )


def test_a_run_that_only_stripped_a_rule_is_touched() -> None:
    assert PermissionChange(stripped=(("settings.json", "A"),)).touched


def test_a_run_that_changed_nothing_is_not_touched() -> None:
    assert not PermissionChange(left_in_shared=("A",)).touched


def test_notes_are_report_lines_for_files_biff_chose_not_to_edit() -> None:
    change = PermissionChange(notes=("Permission cleanup skipped for A: why",))
    assert change.lines("added to") == ["Permission cleanup skipped for A: why"]
