"""Tests for the benchmark report writer."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests._report import say

if TYPE_CHECKING:
    import pytest


def test_say_writes_one_line_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    say("avg=1.0ms")
    assert capsys.readouterr().out == "avg=1.0ms\n"


def test_say_with_no_text_writes_a_blank_line(
    capsys: pytest.CaptureFixture[str],
) -> None:
    say()
    assert capsys.readouterr().out == "\n"
