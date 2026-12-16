"""``biff doctor``'s end-to-end channel check, with a fake biffd client (DES-087)."""

from __future__ import annotations

import asyncio
import time
from datetime import UTC, datetime

import pytest

from biff.plugins.claude_code.channel_check_ask import (
    CheckNotSentError,
    SessionsNotListedError,
)
from biff.plugins.claude_code.channel_check_report import ChannelCheckReport
from biff.wire.models import UserSession

_NOW = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)


class _Ask:
    """The doctor's biffd client: it lists sessions; each answers after its delay."""

    def __init__(
        self,
        sessions: list[UserSession] | None = None,
        delays: dict[str, float | None] | None = None,
        *,
        fails: Exception | None = None,
        list_fails: Exception | None = None,
    ) -> None:
        self._sessions = tuple(sessions or ())
        self._delays = delays or {}
        self._fails = fails
        self._list_fails = list_fails
        self.listed = 0
        self.requested: list[tuple[str, float]] = []

    async def live_sessions(self) -> tuple[UserSession, ...]:
        self.listed += 1
        if self._list_fails is not None:
            raise self._list_fails
        return self._sessions

    async def close(self) -> None:
        pass

    async def confirmed(self, session_key: str, seconds: float) -> bool:
        self.requested.append((session_key, seconds))
        if self._fails is not None:
            raise self._fails
        delay = self._delays.get(session_key)
        if delay is None or delay > seconds:
            await asyncio.sleep(seconds)
            return False
        await asyncio.sleep(delay)
        return True


def _session(tty: str, *, name: str = "", user: str = "kai") -> UserSession:
    return UserSession(user=user, tty=tty, tty_name=name, last_active=_NOW)


def _report(
    ask: _Ask,
    *,
    timeout: float = 30.0,
    users: tuple[str, ...] = ("kai",),
) -> ChannelCheckReport:
    return ChannelCheckReport(users, ask=lambda: ask, timeout=timeout)


async def test_a_session_that_answers_is_channel_live() -> None:
    ask = _Ask([_session("abc", name="tty1")], {"kai:abc": 0.0})
    (line,) = await _report(ask).results()
    assert line.message == "kai:tty1: channel live"
    assert line.passed
    assert not line.required  # doctor never fails on a channel


async def test_a_session_that_does_not_answer_points_at_the_gates() -> None:
    ask = _Ask([_session("abc", name="tty1")])
    (line,) = await _report(ask, timeout=0.05).results()
    assert line.message.startswith("kai:tty1: channel not confirmed")
    assert "Channels" in line.message  # points at the gate checks, not their text
    assert not line.passed
    assert not line.required


async def test_each_session_gets_its_own_line() -> None:
    ask = _Ask([_session("a", name="tty1"), _session("b", name="tty2")], {"kai:a": 0.0})
    lines = await _report(ask, timeout=0.05).results()
    assert sorted(key for key, _ in ask.requested) == ["kai:a", "kai:b"]
    assert [(ln.message.split(":")[1].split()[0], ln.passed) for ln in lines] == [
        ("tty1", True),
        ("tty2", False),
    ]


async def test_the_wait_is_the_report_timeout_in_seconds() -> None:
    ask = _Ask([_session("a")], {"kai:a": 0.0})
    await _report(ask, timeout=12.5).results()
    assert ask.requested == [("kai:a", 12.5)]


async def test_sessions_that_take_a_second_are_waited_for_together() -> None:
    """Three 1 s sessions finish in about 1 s: serial checks would take 3 s."""
    sessions = [_session(t) for t in "abc"]
    ask = _Ask(sessions, {"kai:a": 1.0, "kai:b": 1.0, "kai:c": 1.0})
    started = time.monotonic()
    lines = await _report(ask, timeout=5).results()
    elapsed = time.monotonic() - started
    assert all(ln.passed for ln in lines)
    assert 0.9 <= elapsed < 2.0


async def test_a_session_that_never_answers_ends_at_the_timeout() -> None:
    ask = _Ask([_session("a"), _session("b")], {"kai:a": 0.0})
    started = time.monotonic()
    lines = await asyncio.wait_for(_report(ask, timeout=0.5).results(), 5)
    elapsed = time.monotonic() - started
    assert [ln.passed for ln in lines] == [True, False]
    assert 0.45 <= elapsed < 1.5


async def test_an_answer_later_than_the_timeout_is_not_confirmed() -> None:
    ask = _Ask([_session("a")], {"kai:a": 2.0})
    (line,) = await asyncio.wait_for(_report(ask, timeout=0.3).results(), 5)
    assert not line.passed


async def test_a_session_without_a_name_is_named_by_its_tty() -> None:
    ask = _Ask([_session("abc12345")], {"kai:abc12345": 0.0})
    (line,) = await _report(ask).results()
    assert line.message == "kai:abc12345: channel live"


async def test_no_sessions_is_one_informational_line() -> None:
    (line,) = await _report(_Ask()).results()
    assert "nothing to check" in line.message
    assert not line.required


async def test_no_handle_is_one_informational_line_and_asks_nothing() -> None:
    ask = _Ask([_session("a")])
    (line,) = await _report(ask, users=()).results()
    assert "no biff handle" in line.message
    assert ask.listed == 0
    assert not line.required


@pytest.mark.parametrize("error", [SessionsNotListedError("biffd is down")])
async def test_a_failed_listing_is_not_reported_as_no_session(
    error: SessionsNotListedError,
) -> None:
    """A listing that failed must not read as "nothing running"."""
    (line,) = await _report(_Ask([_session("a")], list_fails=error)).results()
    assert line.message == "could not list the running biff sessions (biffd is down)"
    assert "nothing to check" not in line.message
    assert not line.required


# -- the ask goes through biffd, and says so when biffd cannot be asked ---------


async def test_a_check_that_was_not_sent_says_why() -> None:
    ask = _Ask(
        [_session("a", name="tty1")],
        fails=CheckNotSentError("biffd is not answering on 127.0.0.1:8424"),
    )
    (line,) = await _report(ask).results()
    assert line.message == (
        "kai:tty1: channel not confirmed "
        "(not sent: biffd is not answering on 127.0.0.1:8424)"
    )
    assert not line.passed
    assert not line.required


# -- every handle an MCP server in the repo would register under ----------------


async def test_each_handles_sessions_are_asked_and_others_are_not() -> None:
    sessions = [
        _session("h", user="kai"),
        _session("a", user="claude"),
        _session("x", user="eric"),
    ]
    ask = _Ask(sessions, {"kai:h": 0.0, "claude:a": 0.0})
    lines = await _report(ask, users=("claude", "kai")).results()
    assert sorted(ln.message for ln in lines) == [
        "claude:a: channel live",
        "kai:h: channel live",
    ]
    assert sorted(key for key, _ in ask.requested) == ["claude:a", "kai:h"]


async def test_sessions_of_other_handles_alone_are_nothing_to_check() -> None:
    (line,) = await _report(_Ask([_session("x", user="eric")])).results()
    assert "nothing to check" in line.message


# -- text from the relay never reaches the terminal raw -------------------------


async def test_escape_sequences_in_a_session_name_are_stripped() -> None:
    evil = "tty\x1b]0;pwned\x07\x1b[2J1"
    ask = _Ask([_session("a", name=evil)], {"kai:a": 0.0})
    (line,) = await _report(ask).results()
    assert "\x1b" not in line.message
    assert "\x07" not in line.message
    assert line.message.endswith("channel live")
