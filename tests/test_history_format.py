"""Tests for biff.daemon.domain.history_format: session history and inbox tables."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from biff.daemon.domain.history_format import format_last, format_read, pair_events
from biff.wire.models import Message, SessionEvent


def _event(kind: str, key: str, at: datetime) -> SessionEvent:
    return SessionEvent(
        session_key=key,
        event=kind,
        user="kai",
        tty_name="tty1",
        timestamp=at,
    )


class TestHistory:
    def test_pairs_login_with_later_logout(self) -> None:
        t = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
        login = _event("login", "k", t)
        logout = _event("logout", "k", t + timedelta(hours=2))
        assert pair_events([login, logout]) == [(login, logout)]

    def test_no_rows_says_so(self) -> None:
        assert format_last([], set()) == "No session history."

    def test_active_session_is_still_logged_in(self) -> None:
        login = _event("login", "k", datetime(2026, 1, 1, tzinfo=UTC))
        assert "still logged in" in format_last([(login, None)], {"k"})


class TestRead:
    def test_count_leads_the_table(self) -> None:
        msg = Message(
            from_user="eric",
            to_user="kai",
            body="hello",
            timestamp=datetime(2026, 1, 1, tzinfo=UTC),
        )
        out = format_read([msg])
        assert "1 new message" in out
        assert "hello" in out
