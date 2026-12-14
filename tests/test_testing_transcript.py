"""Tests for ``biff.testing.transcript``: how a recorded call reads as a command."""

from __future__ import annotations

import pytest

from biff.testing.transcript import TranscriptEntry


def _entry(tool: str, arguments: dict[str, object], user: str = "") -> TranscriptEntry:
    return TranscriptEntry(tool=tool, arguments=arguments, result="", user=user)


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("plan", {"message": "ship it"}, '> /plan "ship it"'),
        ("finger", {"user": "eric"}, "> /finger eric"),
        ("mesg", {"enabled": True}, "> /mesg on"),
        ("mesg", {"enabled": False}, "> /mesg off"),
        ("write", {"to": "eric", "message": "hi"}, '> /write eric "hi"'),
        ("read_messages", {}, "> /read"),
        ("who", {}, "> /who"),
    ],
)
def test_a_known_tool_reads_as_its_slash_command(
    tool: str, arguments: dict[str, object], expected: str
) -> None:
    assert _entry(tool, arguments).command() == expected


@pytest.mark.parametrize(
    ("tool", "arguments", "expected"),
    [
        ("plan", {}, "> /plan"),
        ("finger", {"other": 1}, "> /finger other=1"),
        ("mesg", {}, "> /mesg"),
        ("write", {"to": "eric"}, "> /write to='eric'"),
        ("tty", {"name": "a b"}, "> /tty name='a b'"),
    ],
)
def test_a_call_without_the_arguments_its_form_shows_reads_generically(
    tool: str, arguments: dict[str, object], expected: str
) -> None:
    assert _entry(tool, arguments).command() == expected


def test_the_calling_user_leads_the_command() -> None:
    assert _entry("who", {}, user="kai").command() == "kai > /who"
