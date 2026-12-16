"""Text from another process is cleaned line by line, keeping its breaks."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.commands.safe_lines import SafeLines

if TYPE_CHECKING:
    import pytest


def test_each_line_is_cleaned_and_the_breaks_stay() -> None:
    text = "Error: refused\x1b[2J\n\n▶ eric: hi\x07"
    assert str(SafeLines(text)) == "Error: refused[2J\n\n▶ eric: hi"


def test_one_line_is_cleaned_like_any_other() -> None:
    assert str(SafeLines("plain")) == "plain"


def test_the_repr_names_the_text() -> None:
    assert repr(SafeLines("a\nb")) == "SafeLines('a\\nb')"


def test_failed_prints_the_cleaned_error_to_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    SafeLines.failed(RuntimeError("one\x1b[31m\ntwo"))

    assert capsys.readouterr().err == "Error: one[31m\ntwo\n"
