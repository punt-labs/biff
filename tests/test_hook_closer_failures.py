"""What the SessionEnd closer does when biffd cannot, or may not, end the session."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import ConnectionLostError, DaemonError
from biff.client.identity import ClientIdentity
from biff.client.markers import PlanGate, write_plan_marker
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook import handle_session_end
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.plugins.claude_code.session_errors import SessionNotEndedError
from biff.session_handle import SessionHandleStore
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

_PAYLOAD: dict[str, object] = {"session_id": "sess-1", "cwd": "/work/repo"}


class _Client:
    """A connected client whose ``end`` request fails as configured."""

    def __init__(self, failure: Exception | None) -> None:
        self._failure = failure

    async def request(self, method: str) -> None:
        assert method == "end"
        if self._failure is not None:
            raise self._failure

    async def close(self) -> None:
        return None


def _daemon(
    tmp_path: Path,
    connect: Callable[[ClientIdentity], Awaitable[DaemonClient]],
    *,
    deadline: float = 5.0,
    started: float | None = None,
) -> HookDaemon:
    return HookDaemon(
        connect=connect,
        unread_dir=tmp_path / "unread",
        handles=SessionHandleStore(tmp_path / "sessions"),
        deadline=deadline,
        started=time.time() if started is None else started,
    )


def _refusing(
    failure: Exception,
) -> Callable[[ClientIdentity], Awaitable[DaemonClient]]:
    async def connect(_identity: ClientIdentity) -> DaemonClient:
        raise failure

    return connect


def _connecting(
    failure: Exception | None,
) -> Callable[[ClientIdentity], Awaitable[DaemonClient]]:
    async def connect(_identity: ClientIdentity) -> DaemonClient:
        return cast("DaemonClient", _Client(failure))

    return connect


def _leave_handle(tmp_path: Path) -> SessionHandleStore:
    handles = SessionHandleStore(tmp_path / "sessions")
    handles.write(SessionRouting("sess-1"), "kai:abc")
    return handles


@pytest.mark.parametrize(
    "failure",
    [
        ConnectionLostError("biffd closed the connection"),
        ConnectionError("biffd is not installed"),
        TimeoutError(),
        DaemonError(ErrorCode.SESSION_ENDED, "biffd holds no session sess-1"),
    ],
)
async def test_biffd_not_reached_is_logged_and_its_local_files_removed(
    tmp_path: Path, failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    handles = _leave_handle(tmp_path)
    closer = DaemonSessionCloser(_daemon(tmp_path, _refusing(failure)))

    with caplog.at_level(logging.WARNING):
        settled = await closer.end(_PAYLOAD)

    assert settled == "fallback"
    assert "could not end session sess-1" in caplog.text
    # Nothing else cleans up after a session biffd never ended: its files go here.
    assert handles.read(SessionRouting("sess-1")) is None
    assert "removed its local files" in caplog.text


async def test_a_refusal_for_a_newer_run_is_a_warning_and_leaves_the_files(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    handles = _leave_handle(tmp_path)
    refusal = DaemonError(ErrorCode.SESSION_REPLACED, "run 1 is not the current run")
    closer = DaemonSessionCloser(_daemon(tmp_path, _refusing(refusal)))

    with caplog.at_level(logging.WARNING):
        settled = await closer.end(_PAYLOAD)

    assert settled == "replaced"  # a newer run owns it; no cleanup may touch it
    assert handles.read(SessionRouting("sess-1")) == "kai:abc"
    assert "newer run" in caplog.text


async def test_a_connection_lost_mid_end_is_uncertain_so_no_cleanup_and_no_wipe(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    handles = _leave_handle(tmp_path)
    lost = ConnectionLostError("biffd closed the connection")
    closer = DaemonSessionCloser(_daemon(tmp_path, _connecting(lost)))

    with caplog.at_level(logging.WARNING):
        settled = await closer.end(_PAYLOAD)

    # biffd may have finished the end, or a newer run may own the session: the
    # local cleanup could remove that run's files, so it does not run.
    assert settled == "uncertain"
    assert handles.read(SessionRouting("sess-1")) == "kai:abc"
    assert "may or may not have ended" in caplog.text


async def test_a_session_biffd_reports_already_ended_is_cleared(
    tmp_path: Path,
) -> None:
    handles = _leave_handle(tmp_path)
    ended = DaemonError(ErrorCode.SESSION_ENDED, "session sess-1 ended")
    closer = DaemonSessionCloser(_daemon(tmp_path, _connecting(ended)))

    assert await closer.end(_PAYLOAD) == "ended"
    assert handles.read(SessionRouting("sess-1")) is None


async def test_the_deadline_counts_the_time_the_process_took_to_start(
    tmp_path: Path,
) -> None:
    async def slow(_identity: ClientIdentity) -> DaemonClient:
        await asyncio.sleep(30)
        raise AssertionError

    # The process started 100 s ago: the budget is gone, so only the floor is left.
    daemon = _daemon(tmp_path, slow, deadline=8.0, started=time.time() - 100)
    start = time.monotonic()

    assert await DaemonSessionCloser(daemon).end(_PAYLOAD) == "fallback"

    assert time.monotonic() - start < 5.0


@pytest.mark.parametrize(
    "refusal",
    [
        DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's"),
        DaemonError(ErrorCode.UNSUPPORTED_VERSION, "client speaks protocol 1"),
    ],
)
async def test_a_refusal_keeps_the_local_state_and_says_so_where_the_user_looks(
    refusal: DaemonError,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    handles = _leave_handle(tmp_path)
    closer = DaemonSessionCloser(_daemon(tmp_path, _refusing(refusal)))

    with caplog.at_level(logging.WARNING):
        outcome = await closer.end(_PAYLOAD)

    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert outcome == "refused"
    assert handles.read(SessionRouting("sess-1")) == "kai:abc"  # nothing was removed
    assert "removed its local status files" not in caplog.text
    assert [str(refusal) in e for e in errors] == [False]  # the log holds the code
    assert [f"answered {refusal.code.value}" in e for e in errors] == [True]
    assert str(refusal) in capsys.readouterr().err


async def test_a_failure_removing_the_files_after_a_confirmed_end_is_still_an_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _leave_handle(tmp_path)

    def denied(_self: HookDaemon, _routing: SessionRouting) -> None:
        raise PermissionError

    monkeypatch.setattr(HookDaemon, "forget", denied)
    closer = DaemonSessionCloser(_daemon(tmp_path, _connecting(None)))

    with caplog.at_level(logging.WARNING):
        settled = await closer.end(_PAYLOAD)

    assert settled == "ended"
    assert "could not remove" in caplog.text


class TestPlanMarkerAtSessionEnd:
    """The ending session's plan goes only when biffd accepts the end as its run's."""

    @pytest.fixture(autouse=True)
    def _plan(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HOME", str(tmp_path))
        write_plan_marker("/work/repo", "sess-1", "the resumed run's plan")

    @staticmethod
    def _end_through(
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        connect: Callable[[ClientIdentity], Awaitable[DaemonClient]],
    ) -> None:
        closer = DaemonSessionCloser(_daemon(tmp_path, connect))
        monkeypatch.setattr(DaemonSessionCloser, "for_host", lambda: closer)
        handle_session_end(_PAYLOAD)

    def test_a_replaced_runs_late_exit_leaves_the_new_runs_plan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        newer = DaemonError(ErrorCode.SESSION_REPLACED, "run 1 is not the current run")

        self._end_through(monkeypatch, tmp_path, _refusing(newer))

        assert PlanGate.has("/work/repo", "sess-1")

    def test_the_current_runs_exit_clears_its_plan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._end_through(monkeypatch, tmp_path, _connecting(None))

        assert not PlanGate.has("/work/repo", "sess-1")

    def test_an_end_biffd_refuses_keeps_the_plan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refusal = DaemonError(ErrorCode.INVALID_PARAMS, "relay settings differ")

        with pytest.raises(SessionNotEndedError):
            self._end_through(monkeypatch, tmp_path, _refusing(refusal))

        assert PlanGate.has("/work/repo", "sess-1")

    def test_an_unreachable_biffd_keeps_the_plan(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._end_through(monkeypatch, tmp_path, _refusing(ConnectionError("down")))

        assert PlanGate.has("/work/repo", "sess-1")
