"""SessionEnd asks biffd to end the session."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from biff.active_marker import ActiveMarker
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook import handle_session_end
from biff.wire._stdlib import active_dir, biff_data_dir
from biff.wire.session_routing import SessionRouting
from tests._unused import unused

if TYPE_CHECKING:
    from pathlib import Path


def _sentinels(repo_name: str) -> Path:
    """The directory no process may write sentinels into; biffd owns shutdown."""
    return biff_data_dir() / "sentinels" / repo_name


class _Recording:
    def __init__(self) -> None:
        self.ended: list[dict[str, object]] = []

    async def end(self, data: dict[str, object]) -> str:
        self.ended.append(data)
        return "ended"


class _Declines:
    async def end(self, data: dict[str, object]) -> str:
        unused(data)
        return "fallback"


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))


def test_the_session_in_the_payload_is_ended_through_biffd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closer = _Recording()
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: closer)

    handle_session_end({"session_id": "sess-1"})

    assert closer.ended == [{"session_id": "sess-1"}]
    assert not _sentinels("any").exists()


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "work" / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    monkeypatch.chdir(repo)
    return repo


def test_when_biffd_answers_fallback_no_sentinel_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, monkeypatch)
    key = SessionRouting("sess-1").session_key("kai")
    ActiveMarker("repo", key, str(repo)).write()
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Declines())

    handled = handle_session_end({"session_id": "sess-1", "cwd": str(repo)})

    assert handled == 0
    assert not _sentinels("repo").exists()


@pytest.mark.parametrize(
    "payload",
    [{}, {"session_id": ""}, {"session_id": "bad id!"}, {"session_id": 7}],
    ids=["missing", "empty", "malformed", "not-a-string"],
)
def test_a_payload_naming_no_session_reaps_no_marker_even_with_biffd_down(
    payload: dict[str, object], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """With no session to name, every window of the checkout is a live sibling."""
    repo = _repo(tmp_path, monkeypatch)
    keys = [SessionRouting(s).session_key("kai") for s in ("sess-1", "sess-2")]
    for key in keys:
        ActiveMarker("repo", key, str(repo)).write()
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Declines())

    handled = handle_session_end({**payload, "cwd": str(repo)})

    kept = sorted(p.name for p in active_dir().iterdir())
    assert (handled, kept, _sentinels("repo").exists()) == (
        0,
        sorted(k.replace(":", "-") for k in keys),
        False,
    )
