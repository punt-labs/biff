"""With ``mcp.transport: daemon`` SessionEnd asks biffd to end the session."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING

import pytest

from biff._stdlib import active_dir, sentinel_dir
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook import handle_session_end
from biff.session_registry import write_active_session
from biff.session_routing import SessionRouting

if TYPE_CHECKING:
    from pathlib import Path


class _Recording:
    def __init__(self) -> None:
        self.ended: list[dict[str, object]] = []

    async def end(self, data: dict[str, object]) -> str:
        self.ended.append(data)
        return "ended"


class _Declines:
    async def end(self, data: dict[str, object]) -> str:
        return "fallback"


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("BIFF_MCP_TRANSPORT", "daemon")


def test_the_session_in_the_payload_is_ended_through_biffd(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    closer = _Recording()
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: closer)

    handle_session_end({"session_id": "sess-1"})

    assert closer.ended == [{"session_id": "sess-1"}]
    assert not sentinel_dir("any").exists()


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "work" / "repo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)  # noqa: S603, S607
    monkeypatch.chdir(repo)
    return repo


def test_when_biffd_cannot_end_it_the_marker_becomes_a_sentinel(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repo = _repo(tmp_path, monkeypatch)
    key = SessionRouting("sess-1").session_key("kai")
    write_active_session("repo", key, worktree_root=str(repo))
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Declines())

    handled = handle_session_end({"session_id": "sess-1", "cwd": str(repo)})

    assert handled == 1
    assert (sentinel_dir("repo") / key.replace(":", "-")).read_text() == key


def test_a_live_sibling_in_the_same_repo_keeps_its_marker(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The fallback reaps the closing session only: a sibling window is live."""
    repo = _repo(tmp_path, monkeypatch)
    mine = SessionRouting("sess-1").session_key("kai")
    sibling = SessionRouting("sess-2").session_key("kai")
    write_active_session("repo", mine, worktree_root=str(repo))
    write_active_session("repo", sibling, worktree_root=str(repo))
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Declines())

    handle_session_end({"session_id": "sess-1", "cwd": str(repo)})

    reaped = sorted(p.name for p in sentinel_dir("repo").iterdir())
    kept = sorted(p.name for p in active_dir().iterdir())
    assert (reaped, kept) == (
        [mine.replace(":", "-")],
        [sibling.replace(":", "-")],
    )


def test_a_malformed_transport_setting_surfaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BIFF_MCP_TRANSPORT", "carrier-pigeon")

    with pytest.raises(SystemExit):
        handle_session_end({"session_id": "sess-1"})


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
        write_active_session("repo", key, worktree_root=str(repo))
    monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: _Declines())

    handled = handle_session_end({**payload, "cwd": str(repo)})

    kept = sorted(p.name for p in active_dir().iterdir())
    assert (handled, kept, sentinel_dir("repo").exists()) == (
        0,
        sorted(k.replace(":", "-") for k in keys),
        False,
    )
