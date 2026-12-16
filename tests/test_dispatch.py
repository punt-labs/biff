"""Tests for the REPL command parser (biff.commands.dispatch).

Each line becomes the :class:`Call` biffd runs by name, a usage error, or
``None`` for exit.  What biffd answers to a call is tested with the daemon.
"""

from __future__ import annotations

import pytest

from biff.commands.dispatch import Call, available_commands, parse
from biff.wire.command_result import CommandResult


def _call(line: str) -> Call:
    parsed = parse(line)
    assert isinstance(parsed, Call), parsed
    return parsed


def _error(line: str) -> str:
    parsed = parse(line)
    assert isinstance(parsed, CommandResult), parsed
    assert parsed.error
    return parsed.text


class TestAvailableCommands:
    def test_lists_all_commands(self) -> None:
        assert available_commands() == [
            "finger",
            "last",
            "mesg",
            "plan",
            "read",
            "status",
            "tty",
            "wall",
            "who",
            "write",
        ]


class TestParseBasics:
    @pytest.mark.parametrize("line", ["", "   "])
    def test_blank_line_is_an_empty_result(self, line: str) -> None:
        assert parse(line) == CommandResult(text="")

    @pytest.mark.parametrize("line", ["exit", "quit", "EXIT", "Quit"])
    def test_exit_and_quit_end_the_session(self, line: str) -> None:
        assert parse(line) is None

    def test_unknown_command(self) -> None:
        assert "Unknown command: foobar" in _error("foobar")

    def test_command_names_are_case_insensitive(self) -> None:
        assert _call("WHO") == Call("who", {})

    def test_unterminated_quote_is_a_parse_error(self) -> None:
        assert "Parse error" in _error('plan "unterminated')


class TestParseCommands:
    def test_who(self) -> None:
        assert _call("who") == Call("who", {})

    def test_read(self) -> None:
        assert _call("read") == Call("read", {})

    def test_status(self) -> None:
        assert _call("status") == Call("status", {})

    @pytest.mark.parametrize(
        ("line", "message"),
        [
            ('plan "working on tests"', "working on tests"),
            ("plan fixing the bug", "fixing the bug"),
            ("plan 'multi word plan'", "multi word plan"),
            ("plan clear", ""),
        ],
    )
    def test_plan(self, line: str, message: str) -> None:
        assert _call(line) == Call("plan", {"message": message})

    def test_write(self) -> None:
        assert _call('write @kai "hello there"') == Call(
            "write", {"to": "@kai", "message": "hello there"}
        )

    def test_finger(self) -> None:
        assert _call("finger kai") == Call("finger", {"user": "kai"})

    def test_mesg(self) -> None:
        assert _call("mesg off") == Call("mesg", {"value": "off"})

    def test_tty(self) -> None:
        assert _call("tty dev") == Call("tty", {"name": "dev"})

    def test_last_defaults(self) -> None:
        assert _call("last") == Call("last", {"user": "", "count": 25})

    def test_last_user_and_count(self) -> None:
        assert _call("last --count 5 kai") == Call("last", {"user": "kai", "count": 5})

    def test_wall_with_no_message_reads_the_wall(self) -> None:
        assert _call("wall") == Call(
            "wall", {"message": "", "duration": "", "clear": False}
        )

    def test_wall_clear(self) -> None:
        assert _call("wall clear") == Call(
            "wall", {"message": "", "duration": "", "clear": True}
        )

    def test_wall_multiword_with_duration(self) -> None:
        assert _call("wall preparing to merge pr 10m") == Call(
            "wall",
            {"message": "preparing to merge pr", "duration": "10m", "clear": False},
        )

    def test_wall_multiword_no_duration(self) -> None:
        assert _call("wall deploy freeze until 5pm") == Call(
            "wall",
            {"message": "deploy freeze until 5pm", "duration": "", "clear": False},
        )


class TestParseUsageErrors:
    @pytest.mark.parametrize(
        "line",
        [
            "write",
            "write kai",
            "finger",
            "finger a b",
            "plan",
            "mesg",
            "tty a b",
            "wall clear extra",
            "last --count",
            "last a b",
            "who extra",
        ],
    )
    def test_misused_command_is_a_usage_error(self, line: str) -> None:
        assert "Usage" in _error(line)

    def test_last_count_must_be_a_number(self) -> None:
        assert "--count must be a number" in _error("last --count many")
