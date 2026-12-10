"""SessionLifecycle opens and ends a session through biffd."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.session_errors import SessionNotEndedError
from biff.plugins.claude_code.session_lifecycle import SessionLifecycle

if TYPE_CHECKING:
    from biff.plugins.claude_code.daemon_session_end import EndOutcome


class _Recording:
    """A closer that records what it was asked and answers as configured."""

    _outcome: EndOutcome

    def __init__(self, outcome: EndOutcome = "ended") -> None:
        self.ended: list[dict[str, object]] = []
        self._outcome = outcome

    async def end(self, data: dict[str, object]) -> EndOutcome:
        self.ended.append(data)
        return self._outcome


@pytest.fixture
def closer(monkeypatch: pytest.MonkeyPatch) -> _Recording:
    recording = _Recording()
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: recording)
    return recording


def test_a_session_ends_through_biffd(closer: _Recording) -> None:
    data: dict[str, object] = {"session_id": "s1", "cwd": "/anywhere"}

    assert SessionLifecycle(data).end() == 1
    assert closer.ended == [data]


@pytest.mark.parametrize("reason", ["resume", "clear", "logout", "other"])
def test_every_reason_ends_the_session(closer: _Recording, reason: str) -> None:
    # /resume inside a session switches to a different session id: the old one
    # has ended whatever the reason says, and the run check protects a session
    # that is really reopened.
    data: dict[str, object] = {"session_id": "s1", "reason": reason}

    assert SessionLifecycle(data).end() == 1
    assert closer.ended == [data]


def test_a_closer_that_could_not_reach_biffd_ended_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recording = _Recording("fallback")
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: recording)

    assert SessionLifecycle({"session_id": "s1"}).end() == 0


def test_a_payload_without_a_session_id_is_logged_and_asks_biffd_nothing(
    closer: _Recording, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        handled = SessionLifecycle({"cwd": "/anywhere"}).end()

    assert handled == 0
    assert closer.ended == []
    assert "no usable session_id" in caplog.text


@pytest.mark.parametrize(
    ("outcome", "said", "not_said"),
    [
        ("uncertain", "outcome is unknown", "nothing was ended"),
        ("refused", "refused the session end", "unknown"),
    ],
)
def test_an_end_biffd_did_not_confirm_raises(
    outcome: EndOutcome,
    said: str,
    not_said: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recording = _Recording(outcome)
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: recording)

    with pytest.raises(SessionNotEndedError) as caught:
        SessionLifecycle({"session_id": "s1"}).end()

    # An unconfirmed end is not a failed end: biffd may have taken it.
    assert (said in str(caught.value), not_said in str(caught.value)) == (True, False)


def test_an_end_left_to_a_newer_run_counts_no_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Recording("replaced"))

    assert SessionLifecycle({"session_id": "s1"}).end() == 0
