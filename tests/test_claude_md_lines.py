"""Tests for the import-line text rules in ``claude_md_lines``."""

from __future__ import annotations

import pytest

from biff.plugins.claude_code.claude_md_lines import ImportLines, MarkdownText

_LINE = "@.punt-labs/biff/CLAUDE.md"


def test_an_import_line_that_is_not_a_lone_at_line_is_refused() -> None:
    with pytest.raises(ValueError, match="begin with '@'"):
        ImportLines("biff/CLAUDE.md")


def test_present_ignores_a_copy_inside_a_code_fence() -> None:
    lines = ImportLines(_LINE)
    assert lines.present(f"```\n{_LINE}\n```\n") is False
    assert lines.present(f"intro\n{_LINE}\n") is True


def test_inserted_keeps_the_files_line_endings() -> None:
    assert ImportLines(_LINE).inserted("a\r\n") == f"a\r\n{_LINE}\r\n"


def test_removed_drops_every_top_level_copy_and_keeps_the_fenced_one() -> None:
    text = f"{_LINE}\nkeep\n{_LINE}\n```\n{_LINE}\n```\n"
    assert ImportLines(_LINE).removed(text) == f"keep\n```\n{_LINE}\n```\n"


def test_is_left_open_is_true_only_when_a_fence_never_closes() -> None:
    assert MarkdownText.is_left_open("```\ncode\n") is True
    assert MarkdownText.is_left_open("```\ncode\n```\n") is False
