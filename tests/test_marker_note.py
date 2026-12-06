"""The SessionStart note for an unreadable enablement marker."""

from __future__ import annotations

from biff.plugins.claude_code.marker_note import UnreadableMarkerNote


def test_the_note_names_the_path_and_the_reason() -> None:
    error = PermissionError(13, "Permission denied", "/repo/.punt-labs/biff/enabled")

    note = UnreadableMarkerNote(error).report()

    assert "/repo/.punt-labs/biff/enabled" in note
    assert "Permission denied" in note
    assert "restart Claude Code" in note


def test_a_failure_with_no_path_gives_an_empty_note() -> None:
    error = OSError(2, "No such file or directory")

    assert UnreadableMarkerNote(error).report() == ""
