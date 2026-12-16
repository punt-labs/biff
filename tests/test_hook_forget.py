"""A SessionEnd that biffd cannot take removes only its own session's files."""

from __future__ import annotations

import logging
import os
import time
from typing import TYPE_CHECKING

import pytest

from biff.claude_code.active_marker import ActiveMarker
from biff.claude_code.daemon_session_end import DaemonSessionCloser
from biff.claude_code.hook_daemon import HookDaemon
from biff.client.session_handle import SessionHandleStore
from biff.wire._stdlib import active_dir
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.connection import DaemonClient
    from biff.client.identity import ClientIdentity

_PAYLOAD: dict[str, object] = {"session_id": "sess-1", "cwd": "/work/repo"}
_ROUTING = SessionRouting("sess-1")
_KEY = _ROUTING.session_key("kai")


@pytest.fixture(autouse=True)
def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))


async def _unreachable(_identity: ClientIdentity) -> DaemonClient:
    msg = "biffd is not running"
    raise ConnectionError(msg)


def _closer(tmp_path: Path, started: float) -> DaemonSessionCloser:
    return DaemonSessionCloser(
        HookDaemon(
            connect=_unreachable,
            unread_dir=tmp_path / ".punt-labs" / "biff" / "unread",
            handles=SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions"),
            deadline=5.0,
            started=started,
        )
    )


def _open(
    tmp_path: Path,
    handle: str,
    written: float,
    *,
    marker_key: str = _KEY,
    run: str = "",
) -> Path:
    """Leave a session's marker, unread file and handle; return the marker."""
    ActiveMarker("repo", marker_key, str(tmp_path)).write()
    unread = _ROUTING.unread_path(tmp_path / ".punt-labs" / "biff" / "unread")
    unread.parent.mkdir(parents=True, exist_ok=True)
    unread.write_text("{}")
    store = SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions")
    os.utime(store.write(_ROUTING, handle), (written, written))
    if run:
        store.write_run(_ROUTING, run)
    return active_dir() / marker_key.replace(":", "-")


async def test_a_plain_end_removes_its_own_files(tmp_path: Path) -> None:
    started = time.time()
    marker = _open(tmp_path, _KEY, written=started - 5)

    assert await _closer(tmp_path, started).end(_PAYLOAD) == "fallback"

    store = SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions")
    assert (marker.exists(), store.read(_ROUTING)) == (False, None)


async def test_a_resumed_run_keeps_its_files_when_the_old_end_falls_back(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """``--resume`` reuses the session id: the new run wrote its handle after the
    ending hook started, so the ending hook must leave everything alone."""
    started = time.time()
    marker = _open(tmp_path, _KEY, written=started + 5)

    with caplog.at_level(logging.WARNING):
        assert await _closer(tmp_path, started).end(_PAYLOAD) == "fallback"

    store = SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions")
    unread = _ROUTING.unread_path(tmp_path / ".punt-labs" / "biff" / "unread")
    assert (marker.exists(), store.read(_ROUTING), unread.exists()) == (
        True,
        _KEY,
        True,
    )
    assert "newer run" in caplog.text


def _malformed(kind: str, tmp_path: Path) -> str:
    """Return a handle of *kind*; the path kinds plant a file it would delete."""
    victim = tmp_path / ".punt-labs" / "biff" / "x"
    victim.parent.mkdir(parents=True, exist_ok=True)
    victim.write_text("victim")
    routing_id = _ROUTING.routing_id
    return {
        "dotdot": "../x",
        "absolute": str(victim),
        "newline": f"kai:{routing_id}\nsecond-line",
        "nul": f"kai:{routing_id}\x00",
        "trailing-newline": f"{_KEY}\n",
        "other-session": "kai:someone-elses-routing-id",
    }[kind]


@pytest.mark.parametrize(
    "kind",
    ["dotdot", "absolute", "newline", "nul", "trailing-newline", "other-session"],
)
async def test_what_the_handle_holds_never_names_a_file_to_delete(
    tmp_path: Path, kind: str
) -> None:
    """The marker is found by the session's routing id, not by the handle's text,
    so a handle that is not a key neither deletes elsewhere nor strands the marker."""
    handle = _malformed(kind, tmp_path)
    marker = _open(tmp_path, handle, written=time.time() - 5)
    victim = tmp_path / ".punt-labs" / "biff" / "x"

    await _closer(tmp_path, time.time()).end(_PAYLOAD)

    store = SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions")
    assert (victim.exists(), marker.exists(), store.read(_ROUTING)) == (
        True,
        False,
        None,
    )


async def test_a_user_name_the_talk_grammar_rejects_still_has_its_marker_removed(
    tmp_path: Path,
) -> None:
    """``BIFF_USER=_kai`` is a valid session user; only paths are refused."""
    key = _ROUTING.session_key("_kai")
    started = time.time()
    marker = _open(tmp_path, key, written=started - 5, marker_key=key)

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert not marker.exists()


async def test_a_handle_written_just_before_the_hook_started_is_not_a_resume(
    tmp_path: Path,
) -> None:
    """A process start time read from the kernel can run early by up to a second."""
    started = time.time()
    marker = _open(tmp_path, _KEY, written=started + 0.5)

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert not marker.exists()


async def test_a_fast_resume_inside_the_clock_slack_still_keeps_its_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run that wrote the handle is compared, not clocks: a resumed run is a
    different Claude process even when it began a moment after the old hook."""
    started = time.time()
    marker = _open(tmp_path, _KEY, written=started + 0.1, run="200")
    monkeypatch.setenv("CLAUDE_PID", "100")

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert marker.exists()


async def test_the_same_run_ending_removes_its_files_whatever_the_clocks_say(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = time.time()
    marker = _open(tmp_path, _KEY, written=started + 5, run="100")
    monkeypatch.setenv("CLAUDE_PID", "100")

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert not marker.exists()


async def test_an_unreadable_run_directory_token_ends_as_a_fallback(
    tmp_path: Path,
) -> None:
    async def denied(_identity: ClientIdentity) -> DaemonClient:
        raise PermissionError

    started = time.time()
    marker = _open(tmp_path, _KEY, written=started - 5)
    closer = DaemonSessionCloser(
        HookDaemon(
            connect=denied,
            unread_dir=tmp_path / ".punt-labs" / "biff" / "unread",
            handles=SessionHandleStore(tmp_path / ".punt-labs" / "biff" / "sessions"),
            deadline=5.0,
            started=started,
        )
    )

    assert await closer.end(_PAYLOAD) == "fallback"
    assert not marker.exists()


async def test_biffd_not_reached_says_on_stderr_that_the_row_may_linger(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    started = time.time()
    _open(tmp_path, _KEY, written=started - 5)

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert "may linger" in capsys.readouterr().err


async def test_a_plain_end_removes_every_status_file_of_the_session(
    tmp_path: Path,
) -> None:
    """``.polling`` is written by the poll-config tool beside the other sidecars."""
    started = time.time()
    _open(tmp_path, _KEY, written=started - 5)
    unread = _ROUTING.unread_path(tmp_path / ".punt-labs" / "biff" / "unread")
    leftovers = [
        unread.with_name(f"{unread.stem}{suffix}")
        for suffix in (".nudged", ".active", ".polling")
    ]
    for path in leftovers:
        path.write_text("x")

    await _closer(tmp_path, started).end(_PAYLOAD)

    assert [p.exists() for p in (unread, *leftovers)] == [False] * 4
