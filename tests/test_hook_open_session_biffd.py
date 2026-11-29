"""SessionStart asks biffd to open the session."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.plugins.claude_code import hook
from biff.plugins.claude_code.daemon_session import DaemonSessionOpener
from biff.plugins.claude_code.hook import _open_session
from biff.plugins.claude_code.session_lifecycle import SessionLifecycle

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _Recording:
    def __init__(self) -> None:
        self.asked: list[dict[str, object]] = []

    async def open(self, data: dict[str, object]) -> str:
        self.asked.append(data)
        return "k"


class _Down:
    async def open(self, data: dict[str, object]) -> str:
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
    from biff.plugins.claude_code import hook

    monkeypatch.setattr(hook, "_read_hook_input", lambda: {"session_id": "sid-1"})

    def _failed(_data: dict[str, object]) -> str:
        return "SESSION NOT OPENED"

    monkeypatch.setattr(hook, "_open_session", _failed)

    hook._run_session_start(resume=False)  # pyright: ignore[reportPrivateUsage]

    assert "SESSION NOT OPENED" in capsys.readouterr().out


def _repo_with(tmp_path: Path, config: str) -> Path:
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    if config:
        biff_dir = repo / ".punt-labs" / "biff"
        biff_dir.mkdir(parents=True)
        (biff_dir / "config.yaml").write_text(config)
    return repo


def _note(repo: Path) -> str:
    return SessionLifecycle({"cwd": str(repo)}).stale_transport_note()


def test_a_start_with_no_transport_setting_adds_no_note(tmp_path: Path) -> None:
    assert _note(_repo_with(tmp_path, "")) == ""


def test_a_config_key_is_named_in_the_note_without_its_value(tmp_path: Path) -> None:
    note = _note(_repo_with(tmp_path, "mcp:\n  transport: inprocess\n"))

    assert note.startswith("mcp.transport set but ignored")
    assert "inprocess" not in note


def test_the_variable_is_named_in_the_note_without_its_value(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BIFF_MCP_TRANSPORT", "carrier-pigeon")

    note = _note(_repo_with(tmp_path, ""))

    assert note.startswith("BIFF_MCP_TRANSPORT set but ignored")
    assert "carrier-pigeon" not in note


def test_a_malformed_config_adds_no_note(tmp_path: Path) -> None:
    assert _note(_repo_with(tmp_path, "mcp: [unclosed\n")) == ""


def _opened(_data: dict[str, object]) -> str:
    return ""


def test_the_start_context_carries_the_transport_note(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_with(tmp_path, "mcp:\n  transport: inprocess\n")
    monkeypatch.setattr(
        hook, "_read_hook_input", lambda: {"session_id": "sid-1", "cwd": str(repo)}
    )
    monkeypatch.setattr(hook, "_open_session", _opened)

    hook._run_session_start(resume=False)  # pyright: ignore[reportPrivateUsage]

    assert "mcp.transport set but ignored" in capsys.readouterr().out


def test_a_config_with_an_impossible_date_adds_no_note(tmp_path: Path) -> None:
    assert _note(_repo_with(tmp_path, "when: 2026-02-30\n")) == ""


def test_the_start_context_survives_a_config_with_an_impossible_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _repo_with(tmp_path, "when: 2026-02-30\n")
    monkeypatch.setattr(
        hook, "_read_hook_input", lambda: {"session_id": "sid-1", "cwd": str(repo)}
    )
    monkeypatch.setattr(hook, "_open_session", _opened)

    hook._run_session_start(resume=False)  # pyright: ignore[reportPrivateUsage]

    assert "additionalContext" in capsys.readouterr().out


class _NoSession:
    async def open(self, data: dict[str, object]) -> str | None:
        return None


def test_a_start_with_no_usable_session_id_is_logged_and_told_to_the_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(DaemonSessionOpener, "for_host", lambda: _NoSession())

    note = _open_session({"cwd": "/anywhere"})

    assert "no usable session id" in note
    assert "no usable session_id" in caplog.text


def test_a_config_biff_cannot_read_is_logged_without_its_text(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    repo = _repo_with(tmp_path, "mcp: [unclosed\n")

    assert _note(repo) == ""
    assert "transport note" in caplog.text
    assert "unclosed" not in caplog.text


def test_an_unreadable_config_is_reported_in_the_note(tmp_path: Path) -> None:
    repo = _repo_with(tmp_path, "mcp:\n  transport: inprocess\n")
    config = repo / ".punt-labs" / "biff" / "config.yaml"
    config.chmod(0)
    try:
        note = _note(repo)
    finally:
        config.chmod(0o600)

    assert "config.yaml" in note
    assert "cannot be read" in note


def test_an_empty_mcp_section_is_not_a_transport_setting(tmp_path: Path) -> None:
    assert _note(_repo_with(tmp_path, "mcp: {}\n")) == ""
