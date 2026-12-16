"""Tests for biff.wire.wall_format: wall posts and durations as terminal text."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from biff.wire.models import WallPost
from biff.wire.wall_format import (
    format_remaining,
    format_wall,
    format_wall_confirmation,
    format_wall_status_line,
    parse_duration,
    sanitize_wall_message,
)


def _post(text: str = "deploy at noon") -> WallPost:
    now = datetime.now(UTC)
    return WallPost(
        text=text,
        from_user="kai",
        from_tty="tty1",
        posted_at=now,
        expires_at=now + timedelta(hours=1, minutes=30),
    )


class TestParseDuration:
    def test_empty_is_one_hour(self) -> None:
        assert parse_duration("") == timedelta(hours=1)

    def test_units(self) -> None:
        assert parse_duration("30m") == timedelta(minutes=30)
        assert parse_duration("2h") == timedelta(hours=2)
        assert parse_duration("1d") == timedelta(days=1)

    @pytest.mark.parametrize("bad", ["x", "10", "0m", "4d", "-1h"])
    def test_rejects(self, bad: str) -> None:
        with pytest.raises(ValueError):
            parse_duration(bad)


class TestSanitize:
    def test_collapses_whitespace_and_strips_controls(self) -> None:
        assert sanitize_wall_message("a \x07 \x1b b\n  c") == "a b c"


class TestRendering:
    def test_expired(self) -> None:
        assert format_remaining(datetime.now(UTC) - timedelta(minutes=1)) == "expired"

    def test_wall_names_sender_and_text(self) -> None:
        out = format_wall(_post())
        assert "WALL from" in out
        assert "deploy at noon" in out

    def test_control_only_body_is_explained(self) -> None:
        assert "no printable text" in format_wall_confirmation(_post("\x1b\x07"))

    def test_status_line_ends_with_remaining(self) -> None:
        line = format_wall_status_line(_post())
        assert line.startswith("wall: ")
        assert line.endswith("m)")
