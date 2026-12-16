"""SessionStart asks biffd to open the session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.client.errors import DaemonError
from biff.plugins.claude_code import hook
from biff.plugins.claude_code.daemon_session import DaemonSessionOpener
from biff.plugins.claude_code.hook import _open_session
from biff.wire.frame_reply import ErrorCode
from tests._unused import unused

if TYPE_CHECKING:
    import pytest


class _Recording:
    def __init__(self) -> None:
        self.asked: list[dict[str, object]] = []

    async def open(self, data: dict[str, object]) -> str:
        self.asked.append(data)
        return "k"


class _Down:
    async def open(self, data: dict[str, object]) -> str:
        unused(data)
        msg = "biffd is down"
        raise ConnectionError(msg)


def test_the_opener_is_asked_with_the_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = _Recording()
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: opener)

    _open_session({"session_id": "sid-1"})

    assert opener.asked == [{"session_id": "sid-1"}]


def test_a_daemon_failure_is_logged_and_does_not_break_startup(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _Down())

    _open_session({"session_id": "sid-1"})  # must not raise

    assert "biffd is down" in caplog.text


class _Refused:
    async def open(self, data: dict[str, object]) -> str:
        unused(data)
        raise DaemonError(
            ErrorCode.BAD_HELLO,
            "this process's relay settings must equal biffd's: biffd was started "
            "with BIFF_RELAY_URL, this process sets none",
        )


def test_a_session_that_could_not_be_opened_says_why_and_how_to_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _Refused())

    note = _open_session({"session_id": "sid-1"})

    assert "BIFF_RELAY_URL" in note
    assert "biff doctor" in note


def test_an_unreachable_biffd_is_a_sentence_for_the_model_too(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _Down())

    note = _open_session({"session_id": "sid-1"})

    assert "biffd is down" in note
    assert "biff install" in note


def test_a_session_that_opened_has_nothing_to_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _Recording())

    assert _open_session({"session_id": "sid-1"}) == ""


def test_the_start_context_carries_the_note(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:

    monkeypatch.setattr(hook, "_read_hook_input", lambda: {"session_id": "sid-1"})

    def _failed(_data: dict[str, object]) -> str:
        return "SESSION NOT OPENED"

    monkeypatch.setattr(hook, "_open_session", _failed)

    hook._run_session_start(resume=False)  # pyright: ignore[reportPrivateUsage]

    assert "SESSION NOT OPENED" in capsys.readouterr().out


class _NoSession:
    async def open(self, data: dict[str, object]) -> str | None:
        unused(data)
        return None


def test_a_start_with_no_usable_session_id_is_logged_and_told_to_the_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _NoSession())

    note = _open_session({"cwd": "/anywhere"})

    assert "no usable session id" in note
    assert "no usable session_id" in caplog.text
