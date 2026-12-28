"""Tests for biff status line integration."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from biff.__main__ import app
from biff.claude_code.doctor_checks import DoctorChecks
from biff.claude_code.statusline import (
    _LINE2_IDLE,
    InstallResult,
    UninstallResult,
    _base_segments,
    _biff_segment,
    _context_segment,
    _cost_segment,
    _display_segment,
    _git_branch,
    _git_segment,
    _int_field,
    _is_biff_statusline,
    _parse_session_data,
    _read_unread,
    _resolve_original_command,
    _run_original,
    install,
    read_settings,
    read_stash,
    run_statusline,
    uninstall,
    write_settings,
    write_stash,
)
from biff.wire.git_repo import git_query
from biff.wire.session_routing import SessionRouting
from biff.wire.unread import (
    DisplayItemView,
    SessionUnread,
    as_str_dict,
    read_session_unread,
)

runner = CliRunner()


# --- Settings I/O ----------------------------------------------------------


class TestSettingsIO:
    def test_round_trip(self, tmp_path: Path):
        path = tmp_path / "settings.json"
        data: dict[str, object] = {"statusLine": "echo hi", "other": 42}
        write_settings(path, data)
        assert read_settings(path) == data

    def test_missing_file_returns_empty(self, tmp_path: Path):
        assert read_settings(tmp_path / "nope.json") == {}

    def test_preserves_other_keys(self, tmp_path: Path):
        path = tmp_path / "settings.json"
        original: dict[str, object] = {"theme": "dark", "statusLine": "old"}
        write_settings(path, original)
        loaded = read_settings(path)
        assert loaded["theme"] == "dark"

    def test_creates_parent_dirs(self, tmp_path: Path):
        path = tmp_path / "deep" / "nested" / "settings.json"
        write_settings(path, {"key": "val"})
        assert path.exists()


# --- Stash I/O -------------------------------------------------------------


class TestStashIO:
    def test_round_trip_none(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, None)
        assert read_stash(path) is None

    def test_round_trip_string(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, "echo hello")
        assert read_stash(path) == "echo hello"

    def test_round_trip_object(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        obj: dict[str, object] = {"command": "/usr/local/bin/mystatus"}
        write_stash(path, obj)
        assert read_stash(path) == {"command": "/usr/local/bin/mystatus"}

    def test_missing_file_returns_none(self, tmp_path: Path):
        assert read_stash(tmp_path / "nope.json") is None


# --- Install ----------------------------------------------------------------


class TestInstall:
    def test_fresh_no_existing(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"

        result = install(settings_path, stash_path)

        assert result == InstallResult(installed=True, message="Installed.")
        assert stash_path.exists()
        assert read_stash(stash_path) is None
        settings = read_settings(settings_path)
        sl = settings["statusLine"]
        assert isinstance(sl, dict)
        assert sl["type"] == "command"
        assert "statusline" in sl["command"]

    def test_fresh_with_existing_object(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        obj: dict[str, object] = {
            "type": "command",
            "command": "/bin/mystatus",
        }
        write_settings(settings_path, {"statusLine": obj})

        result = install(settings_path, stash_path)

        assert result.installed
        assert read_stash(stash_path) == obj

    def test_already_installed(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        write_stash(stash_path, None)  # sentinel exists

        result = install(settings_path, stash_path)

        assert result == InstallResult(installed=False, message="Already installed.")

    def test_creates_settings_if_absent(self, tmp_path: Path):
        settings_path = tmp_path / "new" / "settings.json"
        stash_path = tmp_path / "stash.json"

        result = install(settings_path, stash_path)

        assert result.installed
        assert settings_path.exists()


# --- Uninstall --------------------------------------------------------------


class TestUninstall:
    def test_restore_none(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        write_settings(
            settings_path, {"statusLine": "biff statusline", "theme": "dark"}
        )
        write_stash(stash_path, None)

        result = uninstall(settings_path, stash_path)

        assert result == UninstallResult(uninstalled=True, message="Uninstalled.")
        settings = read_settings(settings_path)
        assert "statusLine" not in settings
        assert settings["theme"] == "dark"
        assert not stash_path.exists()

    def test_restore_object(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        obj: dict[str, object] = {"type": "command", "command": "/bin/old"}
        biff_sl: dict[str, object] = {
            "type": "command",
            "command": "biff statusline",
        }
        write_settings(settings_path, {"statusLine": biff_sl})
        write_stash(stash_path, obj)

        result = uninstall(settings_path, stash_path)

        assert result.uninstalled
        assert read_settings(settings_path)["statusLine"] == obj

    def test_not_installed(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"

        result = uninstall(settings_path, stash_path)

        assert result == UninstallResult(uninstalled=False, message="Not installed.")


# --- Session Data Parsing ---------------------------------------------------


class TestParseSessionData:
    def test_valid_json(self) -> None:
        result = _parse_session_data('{"model": "opus", "workspace": "/foo"}')
        assert result == {"model": "opus", "workspace": "/foo"}

    def test_empty_json(self) -> None:
        assert _parse_session_data("{}") == {}

    def test_invalid_json(self) -> None:
        assert _parse_session_data("not json") == {}

    def test_non_dict_json(self) -> None:
        assert _parse_session_data("[1, 2, 3]") == {}

    def test_empty_string(self) -> None:
        assert _parse_session_data("") == {}


class TestAsStrDict:
    def test_dict_passes_through(self) -> None:
        result = as_str_dict({"a": 1, "b": "two"})
        assert result == {"a": 1, "b": "two"}

    def test_non_dict_returns_empty(self) -> None:
        assert as_str_dict("string") == {}
        assert as_str_dict(42) == {}
        assert as_str_dict(None) == {}
        assert as_str_dict([1, 2]) == {}


class TestIntField:
    def test_int_value(self) -> None:
        assert _int_field({"tokens": 5000}, "tokens") == 5000

    def test_float_value(self) -> None:
        assert _int_field({"tokens": 5000.5}, "tokens") == 5000

    def test_missing_key(self) -> None:
        assert _int_field({}, "tokens") == 0

    def test_non_numeric(self) -> None:
        assert _int_field({"tokens": "not a number"}, "tokens") == 0


# --- Base Segments (repo, context, cost) ------------------------------------


class TestGitBranch:
    def test_names_the_checked_out_branch(self, tmp_path: Path) -> None:
        git_query(tmp_path, "init", "-q", "-b", "trunk")
        committed = git_query(
            tmp_path,
            *("-c", "user.name=t", "-c", "user.email=t@example.com"),
            *("-c", "commit.gpgsign=false"),
            *("commit", "-q", "--allow-empty", "-m", "first"),
        )
        assert committed.returncode == 0
        assert _git_branch(str(tmp_path)) == "trunk"

    def test_outside_a_repository_is_empty(self, tmp_path: Path) -> None:
        assert _git_branch(str(tmp_path / "missing")) == ""

    def test_a_stalled_git_is_empty(self, tmp_path: Path) -> None:
        stalled = subprocess.TimeoutExpired(cmd="git", timeout=2)
        with patch("biff.wire.git_repo.subprocess.run", side_effect=stalled):
            assert _git_branch(str(tmp_path)) == ""


class TestGitSegment:
    def test_workspace_string(self, tmp_path: Path) -> None:
        workspace = tmp_path / "my-repo"
        workspace.mkdir()
        session: dict[str, object] = {"workspace": str(workspace)}
        with patch("biff.claude_code.statusline._git_branch", return_value="main"):
            result = _git_segment(session)
        assert result == "my-repo:main"

    def test_workspace_object_with_project_dir(self, tmp_path: Path) -> None:
        workspace = tmp_path / "my-repo"
        workspace.mkdir()
        session: dict[str, object] = {
            "workspace": {
                "project_dir": str(workspace),
                "current_dir": str(workspace),
            }
        }
        with patch("biff.claude_code.statusline._git_branch", return_value="feat/x"):
            result = _git_segment(session)
        assert result == "my-repo:feat/x"

    def test_workspace_object_falls_back_to_current_dir(self, tmp_path: Path) -> None:
        workspace = tmp_path / "another-repo"
        workspace.mkdir()
        session: dict[str, object] = {"workspace": {"current_dir": str(workspace)}}
        with patch("biff.claude_code.statusline._git_branch", return_value=""):
            result = _git_segment(session)
        assert result == "another-repo"

    def test_no_git_shows_dir_only(self, tmp_path: Path) -> None:
        workspace = tmp_path / "plain-dir"
        workspace.mkdir()
        session: dict[str, object] = {"workspace": str(workspace)}
        with patch("biff.claude_code.statusline._git_branch", return_value=""):
            result = _git_segment(session)
        assert result == "plain-dir"

    def test_missing_workspace(self) -> None:
        assert _git_segment({}) == ""

    def test_non_string_workspace(self) -> None:
        assert _git_segment({"workspace": 42}) == ""

    def test_empty_workspace(self) -> None:
        assert _git_segment({"workspace": ""}) == ""

    def test_empty_workspace_object(self) -> None:
        assert _git_segment({"workspace": {}}) == ""


class TestContextSegment:
    def test_low_usage(self) -> None:
        session: dict[str, object] = {
            "context_window": {
                "context_window_size": 200000,
                "current_usage": {
                    "input_tokens": 20000,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            }
        }
        result = _context_segment(session)
        assert result == "10%"
        assert "\033[" not in result  # no color for low usage

    def test_medium_usage_yellow(self) -> None:
        session: dict[str, object] = {
            "context_window": {
                "context_window_size": 200000,
                "current_usage": {
                    "input_tokens": 120000,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            }
        }
        result = _context_segment(session)
        assert "60%" in result
        assert "\033[33m" in result  # yellow

    def test_high_usage_red(self) -> None:
        session: dict[str, object] = {
            "context_window": {
                "context_window_size": 200000,
                "current_usage": {
                    "input_tokens": 170000,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            }
        }
        result = _context_segment(session)
        assert "85%" in result
        assert "\033[31m" in result  # red

    def test_includes_cache_tokens(self) -> None:
        session: dict[str, object] = {
            "context_window": {
                "context_window_size": 200000,
                "current_usage": {
                    "input_tokens": 40000,
                    "cache_creation_input_tokens": 5000,
                    "cache_read_input_tokens": 10000,
                },
            }
        }
        result = _context_segment(session)
        # (40000+5000+10000)/200000 = 27%
        assert result == "27%"

    def test_missing_context_window(self) -> None:
        assert _context_segment({}) == ""

    def test_zero_window_size(self) -> None:
        session: dict[str, object] = {
            "context_window": {
                "context_window_size": 0,
                "current_usage": {"input_tokens": 100},
            }
        }
        assert _context_segment(session) == ""

    def test_non_dict_context_window(self) -> None:
        assert _context_segment({"context_window": "bad"}) == ""

    def test_used_percentage_field(self) -> None:
        session: dict[str, object] = {"context_window": {"used_percentage": 42}}
        assert _context_segment(session) == "42%"

    def test_used_percentage_yellow(self) -> None:
        session: dict[str, object] = {"context_window": {"used_percentage": 65}}
        result = _context_segment(session)
        assert "65%" in result
        assert "\033[33m" in result

    def test_used_percentage_red(self) -> None:
        session: dict[str, object] = {"context_window": {"used_percentage": 90}}
        result = _context_segment(session)
        assert "90%" in result
        assert "\033[31m" in result


class TestCostSegment:
    def test_positive_cost(self) -> None:
        session: dict[str, object] = {"cost": {"total_cost_usd": 1.23}}
        assert _cost_segment(session) == "$1.23"

    def test_zero_cost(self) -> None:
        session: dict[str, object] = {"cost": {"total_cost_usd": 0}}
        assert _cost_segment(session) == ""

    def test_missing_cost(self) -> None:
        assert _cost_segment({}) == ""

    def test_non_dict_cost(self) -> None:
        assert _cost_segment({"cost": "bad"}) == ""

    def test_small_cost(self) -> None:
        session: dict[str, object] = {"cost": {"total_cost_usd": 0.05}}
        assert _cost_segment(session) == "$0.05"


class TestBaseSegments:
    def test_empty_session(self) -> None:
        assert _base_segments({}) == []

    def test_full_session(self) -> None:
        session: dict[str, object] = {
            "workspace": {
                "project_dir": "/srv/test-repo",
                "current_dir": "/srv/test-repo",
            },
            "context_window": {"used_percentage": 25},
            "cost": {"total_cost_usd": 0.50},
        }
        segments = _base_segments(session)
        assert any("test-repo" in s for s in segments)
        assert "$0.50" in segments
        assert "25%" in segments


# --- Biff Segment -----------------------------------------------------------


class TestBiffSegment:
    def test_none_shows_enable_hint(self) -> None:
        result = _biff_segment(None)
        assert "/biff enable" in result
        assert "enable" in result
        assert "\033[2m" in result
        assert "\033[0m" in result

    def test_zero_count_shows_identity(self) -> None:
        assert _biff_segment(SessionUnread("kai", 0, "tty1")) == "kai:tty1(0)"

    def test_user_with_tty(self) -> None:
        result = _biff_segment(SessionUnread("kai", 3, "tty1"))
        assert "kai:tty1(3)" in result
        assert "\033[1;33m" in result
        assert "\033[0m" in result

    def test_user_without_tty(self) -> None:
        result = _biff_segment(SessionUnread("kai", 3, ""))
        assert "kai(3)" in result
        assert "\033[1;33m" in result

    def test_empty_user_uses_biff(self) -> None:
        result = _biff_segment(SessionUnread("", 1, "tty1"))
        assert "biff:tty1(1)" in result

    def test_mesg_off_shows_n(self) -> None:
        result = _biff_segment(SessionUnread("kai", 5, "tty1", biff_enabled=False))
        assert result == "kai:tty1(n)"

    def test_mesg_off_no_bold(self) -> None:
        result = _biff_segment(SessionUnread("kai", 5, "tty1", biff_enabled=False))
        assert "\033[" not in result

    def test_mesg_off_without_tty(self) -> None:
        result = _biff_segment(SessionUnread("kai", 3, "", biff_enabled=False))
        assert result == "kai(n)"


# --- Display Segment --------------------------------------------------------


def _item(text: str, kind: str = "wall") -> DisplayItemView:
    return DisplayItemView(kind=kind, text=text)


class TestDisplaySegment:
    def test_empty_items_returns_empty(self) -> None:
        assert _display_segment(()) == ""

    def test_empty_text_returns_empty(self) -> None:
        assert _display_segment((_item("", "wall"),)) == ""

    def test_wall_bold_red(self) -> None:
        result = _display_segment((_item("eric: release freeze", "wall"),))
        assert result.startswith("▶")
        assert "eric: release freeze" in result
        assert "\033[1;31m" in result
        assert "\033[0m" in result

    def test_talk_bold_yellow(self) -> None:
        result = _display_segment((_item("kai: check PR #42", "talk"),))
        assert result.startswith("▶")
        assert "kai: check PR #42" in result
        assert "\033[1;33m" in result
        assert "\033[0m" in result

    def test_unknown_kind_defaults_yellow(self) -> None:
        result = _display_segment((_item("some text", "other"),))
        assert "\033[1;33m" in result

    def test_sanitizes_ansi(self) -> None:
        result = _display_segment((_item("kai: \033[31mred\033[0m text", "talk"),))
        assert "\033[31m" not in result
        assert "red text" in result

    def test_sanitizes_control_chars(self) -> None:
        result = _display_segment((_item("kai: hello\x00world", "talk"),))
        assert "\x00" not in result
        assert "helloworld" in result

    def test_whitespace_only_returns_empty(self) -> None:
        assert _display_segment((_item("   ", "talk"),)) == ""

    def test_long_text_preserved(self) -> None:
        long_text = "x" * 200
        result = _display_segment((_item(long_text, "wall"),))
        assert "..." not in result
        assert long_text in result

    def test_time_based_rotation(self) -> None:
        items = (
            _item("first", "wall"),
            _item("second", "wall"),
            _item("third", "wall"),
        )
        # With 3 items, time-based index cycles through 0, 1, 2
        # We can't control time.time() easily, but we can verify
        # exactly one item is selected and formatted
        result = _display_segment(items)
        assert result.startswith("▶")
        assert any(text in result for text in ("first", "second", "third"))


# --- Read Session Unread ----------------------------------------------------


class TestReadSessionUnread:
    def test_missing_file(self, tmp_path: Path) -> None:
        assert read_session_unread(tmp_path / "nope.json") is None

    def test_valid_file(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(
            json.dumps(
                {"user": "kai", "count": 5, "tty_name": "tty1", "preview": "@eric"}
            )
        )
        result = read_session_unread(path)
        assert result == SessionUnread("kai", 5, "tty1")

    def test_zero_count(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(
            json.dumps({"user": "kai", "count": 0, "tty_name": "", "preview": ""})
        )
        result = read_session_unread(path)
        assert result is not None
        assert result.count == 0

    def test_invalid_json(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text("not json")
        assert read_session_unread(path) is None

    def test_missing_tty_name_defaults(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(json.dumps({"user": "kai", "count": 2, "preview": ""}))
        result = read_session_unread(path)
        assert result is not None
        assert result.tty_name == ""

    def test_biff_enabled_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(
            json.dumps(
                {
                    "user": "kai",
                    "count": 3,
                    "tty_name": "tty1",
                    "preview": "",
                    "biff_enabled": False,
                }
            )
        )
        result = read_session_unread(path)
        assert result is not None
        assert result.biff_enabled is False

    def test_missing_biff_enabled_defaults_true(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(
            json.dumps({"user": "kai", "count": 2, "tty_name": "tty1", "preview": ""})
        )
        result = read_session_unread(path)
        assert result is not None
        assert result.biff_enabled is True

    def test_display_items_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(
            json.dumps(
                {
                    "user": "kai",
                    "count": 0,
                    "tty_name": "tty1",
                    "display_items": [
                        {"kind": "talk", "text": "eric: hello"},
                        {"kind": "wall", "text": "admin: freeze"},
                    ],
                }
            )
        )
        result = read_session_unread(path)
        assert result is not None
        assert len(result.display_items) == 2
        assert result.display_items[0] == DisplayItemView(
            kind="talk",
            text="eric: hello",
        )
        assert result.display_items[1] == DisplayItemView(
            kind="wall",
            text="admin: freeze",
        )

    def test_missing_display_items_defaults_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "12345.json"
        path.write_text(json.dumps({"user": "kai", "count": 0, "tty_name": "tty1"}))
        result = read_session_unread(path)
        assert result is not None
        assert result.display_items == ()


# --- Resolve Original Command -----------------------------------------------


class TestResolveOriginalCommand:
    def test_no_stash(self, tmp_path: Path):
        assert _resolve_original_command(tmp_path / "nope.json") is None

    def test_null_original(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, None)
        assert _resolve_original_command(path) is None

    def test_string_original(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, "echo hello")
        assert _resolve_original_command(path) == "echo hello"

    def test_object_with_command(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, {"command": "/bin/mystatus"})
        assert _resolve_original_command(path) == "/bin/mystatus"

    def test_object_without_command(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, {"other": "value"})
        assert _resolve_original_command(path) is None

    def test_self_referential_object_returns_none(self, tmp_path: Path):
        """Stash containing biff statusline must not recurse."""
        path = tmp_path / "stash.json"
        write_stash(path, {"type": "command", "command": "/usr/bin/biff statusline"})
        assert _resolve_original_command(path) is None

    def test_self_referential_string_returns_none(self, tmp_path: Path):
        """String-form stash containing biff statusline must not recurse."""
        path = tmp_path / "stash.json"
        write_stash(path, "biff statusline")
        assert _resolve_original_command(path) is None

    def test_non_biff_command_passes(self, tmp_path: Path):
        path = tmp_path / "stash.json"
        write_stash(path, {"type": "command", "command": "/usr/bin/mystatus"})
        assert _resolve_original_command(path) == "/usr/bin/mystatus"


# --- Self-Reference Guard ---------------------------------------------------


class TestIsBiffStatusline:
    def test_biff_statusline_dict(self) -> None:
        assert _is_biff_statusline(
            {"type": "command", "command": "/Users/x/.local/bin/biff statusline"}
        )

    def test_bare_biff_statusline(self) -> None:
        assert _is_biff_statusline({"command": "biff statusline"})

    def test_non_biff_command(self) -> None:
        assert not _is_biff_statusline({"command": "/usr/bin/mystatus"})

    def test_none(self) -> None:
        assert not _is_biff_statusline(None)

    def test_string_with_biff(self) -> None:
        assert _is_biff_statusline("biff statusline")

    def test_string_without_biff(self) -> None:
        assert not _is_biff_statusline("echo hello")

    def test_empty_dict(self) -> None:
        assert not _is_biff_statusline({})


class TestInstallSelfReferenceGuard:
    def test_stashes_null_when_current_is_biff(self, tmp_path: Path):
        """Reinstalling when statusLine is already biff must stash null."""
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        write_settings(
            settings_path,
            {
                "statusLine": {
                    "type": "command",
                    "command": "/Users/x/.local/bin/biff statusline",
                }
            },
        )
        result = install(settings_path, stash_path)
        assert result.installed
        assert read_stash(stash_path) is None

    def test_log_escapes_control_characters_from_settings(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ):
        """A statusLine value from the file cannot forge a log line."""
        settings_path = tmp_path / "settings.json"
        write_settings(
            settings_path,
            {
                "statusLine": {
                    "type": "command",
                    "command": "biff statusline\nFORGED log line",
                }
            },
        )
        with caplog.at_level("WARNING"):
            install(settings_path, tmp_path / "stash.json")
        assert caplog.records
        assert all("\n" not in r.getMessage() for r in caplog.records)

    def test_stashes_original_when_not_biff(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        obj: dict[str, object] = {"type": "command", "command": "/bin/otherstatus"}
        write_settings(settings_path, {"statusLine": obj})
        result = install(settings_path, stash_path)
        assert result.installed
        assert read_stash(stash_path) == obj


# --- Run Original -----------------------------------------------------------


class TestRunOriginal:
    def test_simple_command(self):
        assert _run_original("echo hello", "") == "hello"

    def test_output_that_is_not_text_counts_as_a_failed_command(self) -> None:
        assert _run_original("printf '\\377'", "") is None

    def test_stdin_passthrough(self):
        result = _run_original("cat", "input data")
        assert result == "input data"

    def test_bad_command(self):
        assert _run_original("__nonexistent_cmd_xyz__", "") is None

    def test_failing_command(self):
        assert _run_original("bash -c 'echo partial; exit 1'", "") is None


# --- Run Statusline (integration) ------------------------------------------


_SESSION_ID = "statusline-test-session"
_STDIN = json.dumps({"session_id": _SESSION_ID})


def _write_session_unread(
    unread_dir: Path,
    user: str,
    count: int,
    tty_name: str = "",
    display_items: list[dict[str, str]] | None = None,
) -> None:
    """Write the unread file the server would write for ``_SESSION_ID``."""
    unread_dir.mkdir(parents=True, exist_ok=True)
    path = SessionRouting(_SESSION_ID).unread_path(unread_dir)
    data: dict[str, object] = {
        "user": user,
        "count": count,
        "tty_name": tty_name,
        "display_items": display_items or [],
    }
    path.write_text(json.dumps(data))


class TestRunStatusline:
    def test_no_original_no_unreads(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "/biff enable" in result
        assert _LINE2_IDLE in result

    def test_no_original_with_unreads(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 3, "tty1")
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "kai:tty1(3)" in result
        assert "\033[1;33m" in result

    def test_original_with_unreads(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 2, "tty1")
        write_stash(stash_path, {"type": "command", "command": "echo 42%"})
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "42%" in result
        assert "kai:tty1(2)" in result
        assert " | " in result

    def test_original_no_unreads(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        write_stash(stash_path, {"type": "command", "command": "echo 42%"})
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "42%" in result
        assert "/biff enable" in result
        assert "(0)" not in result
        assert " | " in result

    def test_without_tty_name(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 1)
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "kai(1)" in result
        assert ":" not in result.replace("\033[1;33m", "").replace("\033[0m", "")

    def test_native_segments_with_session_data(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 0, "tty1")
        session_json = json.dumps(
            {
                "session_id": _SESSION_ID,
                "workspace": {
                    "project_dir": "/srv/my-repo",
                    "current_dir": "/srv/my-repo",
                },
                "context_window": {
                    "used_percentage": 25,
                    "context_window_size": 200000,
                },
                "cost": {"total_cost_usd": 1.50},
            }
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = session_json
            result = run_statusline(stash_path, unread_dir)
        assert "my-repo" in result
        assert "25%" in result
        assert "$1.50" in result
        assert "kai:tty1(0)" in result
        assert " | " in result

    def test_original_overrides_base_segments(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 0, "tty1")
        write_stash(stash_path, {"type": "command", "command": "echo custom-base"})
        session_json = json.dumps(
            {
                "session_id": _SESSION_ID,
                "workspace": {
                    "project_dir": "/srv/my-repo",
                    "current_dir": "/srv/my-repo",
                },
                "cost": {"total_cost_usd": 1.50},
            }
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = session_json
            result = run_statusline(stash_path, unread_dir)
        # Original output replaces base segments
        assert "custom-base" in result
        assert "kai:tty1(0)" in result
        # Native segments should NOT appear when original is used
        assert "$1.50" not in result

    def test_wall_on_separate_line(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(
            unread_dir,
            "kai",
            0,
            "tty1",
            display_items=[{"kind": "wall", "text": "eric: release freeze"}],
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        lines = result.split("\n")
        assert len(lines) == 2
        assert "kai:tty1(0)" in lines[0]
        assert lines[1].startswith("▶")
        assert "eric: release freeze" in lines[1]
        assert "\033[1;31m" in lines[1]  # wall = bold red

    def test_no_wall_idle_line_2(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 0, "tty1")
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        lines = result.split("\n")
        assert len(lines) == 2
        assert "kai:tty1(0)" in lines[0]
        assert lines[1] == _LINE2_IDLE

    def test_talk_on_line_2(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(
            unread_dir,
            "kai",
            0,
            "tty1",
            display_items=[{"kind": "talk", "text": "eric: check PR #42"}],
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        lines = result.split("\n")
        assert len(lines) == 2
        assert "kai:tty1(0)" in lines[0]
        assert lines[1].startswith("▶")
        assert "eric: check PR #42" in lines[1]
        # Bold yellow, not bold red (that's wall)
        assert "\033[1;33m" in lines[1]

    def test_display_kind_determines_color(self, tmp_path: Path) -> None:
        """The display queue determines what shows on line 2 — no priority logic."""
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        # Queue rotated wall into view
        _write_session_unread(
            unread_dir,
            "kai",
            0,
            "tty1",
            display_items=[{"kind": "wall", "text": "admin: release freeze"}],
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        lines = result.split("\n")
        assert len(lines) == 2
        assert "admin: release freeze" in lines[1]
        assert "\033[1;31m" in lines[1]  # wall = bold red

    def test_empty_original_falls_back_to_native(self, tmp_path: Path) -> None:
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 0, "tty1")
        write_stash(stash_path, {"type": "command", "command": "printf ''"})
        session_json = json.dumps(
            {
                "session_id": _SESSION_ID,
                "workspace": {
                    "project_dir": "/srv/my-repo",
                    "current_dir": "/srv/my-repo",
                },
                "context_window": {"used_percentage": 25},
                "cost": {"total_cost_usd": 1.50},
            }
        )
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = session_json
            result = run_statusline(stash_path, unread_dir)
        # Empty successful original → its empty output is used (not native segments)
        # but the empty segment is filtered out, leaving just biff
        assert "kai:tty1(0)" in result

    def test_empty_stdin_falls_back_to_env_session_id(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no session JSON on stdin, resolve the session from the env.

        Claude Code's statusLine pipes session JSON on stdin, but the
        ``/biff:read`` mail gate invokes ``biff statusline < /dev/null`` with
        no stdin at all. The session is still identifiable from
        ``CLAUDE_CODE_SESSION_ID`` in the environment, which carries the same
        value the server keys the unread file on. Without this fallback the
        gate reads the generic enable hint for an enabled session and never
        pulls mail.
        """
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 3, "tty1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", _SESSION_ID)
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = ""
            result = run_statusline(stash_path, unread_dir)
        assert "kai:tty1(3)" in result
        assert "/biff enable" not in result

    def test_stdin_session_id_wins_over_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Stdin session JSON takes priority over the env fallback.

        The env fallback is only for the empty-stdin case; when Claude Code
        does pipe session JSON, that id is authoritative even if a stale
        ``CLAUDE_CODE_SESSION_ID`` names a different session.
        """
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 5, "tty1")
        other = SessionRouting("some-other-session").unread_path(unread_dir)
        other.write_text(json.dumps({"user": "eric", "count": 9, "tty_name": "tty2"}))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "some-other-session")
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = _STDIN
            result = run_statusline(stash_path, unread_dir)
        assert "kai:tty1(5)" in result
        assert "eric" not in result

    def test_empty_stdin_and_no_env_shows_enable_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No stdin and no env var leaves the session unidentifiable.

        The enable hint is the correct output here — there is genuinely no
        session to resolve — and the command must not crash.
        """
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 3, "tty1")
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = ""
            result = run_statusline(stash_path, unread_dir)
        assert "/biff enable" in result
        assert "kai:tty1(3)" not in result

    def test_empty_stdin_malformed_env_shows_enable_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A malformed env session id falls through to the enable hint.

        ``SessionRouting`` rejects an id with path separators; the statusline
        must log and degrade to the hint, never crash the status bar.
        """
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 3, "tty1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "../../etc/passwd")
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = ""
            result = run_statusline(stash_path, unread_dir)
        assert "/biff enable" in result

    def test_empty_stdin_env_session_without_file_shows_enable_hint(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A valid env session id with no unread file yields the enable hint.

        The id is well-formed but names a session the server never wrote a
        file for; ``read_session_unread`` returns ``None`` and the segment is
        the hint, with no crash.
        """
        stash_path = tmp_path / "stash.json"
        unread_dir = tmp_path / "unread"
        _write_session_unread(unread_dir, "kai", 3, "tty1")
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "a-session-with-no-file")
        with patch("biff.claude_code.statusline.sys.stdin") as mock_stdin:
            mock_stdin.read.return_value = ""
            result = run_statusline(stash_path, unread_dir)
        assert "/biff enable" in result
        assert "kai:tty1(3)" not in result


# --- CLI integration -------------------------------------------------------


class TestCLI:
    def test_install_fresh(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        with (
            patch("biff.claude_code.statusline.SETTINGS_PATH", settings_path),
            patch("biff.claude_code.statusline.STASH_PATH", stash_path),
        ):
            result = runner.invoke(app, ["install-statusline"])
        assert result.exit_code == 0
        assert "Installed" in result.output

    def test_install_already_installed(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        write_stash(stash_path, None)
        with (
            patch("biff.claude_code.statusline.SETTINGS_PATH", settings_path),
            patch("biff.claude_code.statusline.STASH_PATH", stash_path),
        ):
            result = runner.invoke(app, ["install-statusline"])
        assert result.exit_code == 1
        assert "Already installed" in result.output

    def test_uninstall(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        biff_sl: dict[str, object] = {
            "type": "command",
            "command": "biff statusline",
        }
        write_settings(settings_path, {"statusLine": biff_sl})
        write_stash(stash_path, {"type": "command", "command": "echo old"})
        with (
            patch("biff.claude_code.statusline.SETTINGS_PATH", settings_path),
            patch("biff.claude_code.statusline.STASH_PATH", stash_path),
        ):
            result = runner.invoke(app, ["uninstall-statusline"])
        assert result.exit_code == 0
        assert "Uninstalled" in result.output

    def test_uninstall_not_installed(self, tmp_path: Path):
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        with (
            patch("biff.claude_code.statusline.SETTINGS_PATH", settings_path),
            patch("biff.claude_code.statusline.STASH_PATH", stash_path),
        ):
            result = runner.invoke(app, ["uninstall-statusline"])
        assert result.exit_code == 1
        assert "Not installed" in result.output


def test_a_dead_sessions_unread_file_is_not_shown_to_another_session(
    tmp_path: Path,
) -> None:
    """The status line reads the file of the session id it is given, no other."""
    unread_dir = tmp_path / "unread"
    _write_session_unread(unread_dir, "kai", 7, "tty1")  # the dead session's file

    live = _read_unread({"session_id": "a-different-live-session"}, unread_dir)

    assert live is None


class TestStatuslineFilesHoldingTheWrongJsonShape:
    """A hand-edited file must be reported, not crash or return a wrong type."""

    def test_stash_holding_a_list_reads_as_none(self, tmp_path: Path) -> None:
        stash = tmp_path / "stash.json"
        stash.write_text("[1, 2]")
        assert read_stash(stash) is None

    def test_stash_whose_original_is_a_number_reads_as_none(
        self, tmp_path: Path
    ) -> None:
        stash = tmp_path / "stash.json"
        stash.write_text('{"original": 42}')
        assert read_stash(stash) is None

    def test_settings_holding_a_list_raises_naming_the_file(
        self, tmp_path: Path
    ) -> None:
        path = tmp_path / "settings.json"
        path.write_text("[]")
        with pytest.raises(ValueError, match=r"settings\.json.*list"):
            read_settings(path)


class TestAnUnusableFileIsReportedNotRaised:
    """A hand-edited stash or settings file stops install and uninstall cleanly."""

    def test_uninstall_keeps_everything_when_the_stash_is_not_an_object(
        self, tmp_path: Path
    ) -> None:
        settings_path = tmp_path / "settings.json"
        stash_path = tmp_path / "stash.json"
        biff_line: dict[str, object] = {"type": "command", "command": "biff statusline"}
        write_settings(settings_path, {"statusLine": biff_line})
        stash_path.write_text("[1, 2]")
        result = uninstall(settings_path, stash_path)
        assert not result.uninstalled
        assert str(stash_path) in result.message
        assert stash_path.exists()
        assert read_settings(settings_path) == {"statusLine": biff_line}

    def test_install_reports_a_status_line_that_is_a_number(
        self, tmp_path: Path
    ) -> None:
        settings_path = tmp_path / "settings.json"
        settings_path.write_text('{"statusLine": 7}')
        result = install(settings_path, tmp_path / "stash.json")
        assert not result.installed
        assert "statusLine" in result.message

    def test_doctor_reports_settings_that_are_not_an_object(
        self, tmp_path: Path
    ) -> None:
        settings_path = tmp_path / "settings.json"
        settings_path.write_text("[]")
        check = DoctorChecks(settings_path, {}).statusline()
        assert not check.passed
        assert "settings.json" in check.message


class TestStatuslineCommandKeepsColour:
    """Claude Code reads the command through a pipe, which is not a terminal."""

    def test_ansi_escapes_survive_a_piped_stdout(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            "biff.cli.admin.run_statusline",
            lambda: "\033[1;31mwall\033[0m",
        )
        result = runner.invoke(app, ["statusline"])
        assert result.output == "\033[1;31mwall\033[0m\n"
