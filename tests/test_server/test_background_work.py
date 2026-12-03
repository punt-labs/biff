"""Background work runs apart from its request, keeps its caller, and is never lost."""

from __future__ import annotations

import asyncio
import inspect
import logging
from contextvars import ContextVar
from types import SimpleNamespace
from typing import TYPE_CHECKING

from biff.server.background_work import BackgroundWork
from biff.server.process_session import PROCESS_SESSION

if TYPE_CHECKING:
    import pytest

_REQUEST: ContextVar[object] = ContextVar("request")
_HERE = "biff.server.background_work"


async def _settle() -> None:
    for _ in range(3):
        await asyncio.sleep(0)


def _logged_here(caplog: pytest.LogCaptureFixture) -> str:
    """The text, tracebacks included, of what BackgroundWork itself logged."""
    return "\n".join(
        f"{record.getMessage()}\n{record.exc_text or ''}"
        for record in caplog.records
        if record.name == _HERE
    )


async def test_work_run_later_still_remembers_the_client_that_called(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A talk tool refreshes in the background; its caller is still kept.

    A client of the legacy handshake is told of a changed description only on
    the session a tool call showed, so deferring the refresh must not lose it.
    """
    caller = object()
    kept: list[object] = []

    def get_context() -> SimpleNamespace:
        session = _REQUEST.get(None)
        if session is None:
            msg = "No active context found."
            raise RuntimeError(msg)
        return SimpleNamespace(session=session)

    async def capture(session: object) -> None:
        kept.append(session)

    async def nothing() -> None:
        return None

    monkeypatch.setattr(f"{_HERE}.get_context", get_context)
    monkeypatch.setattr(PROCESS_SESSION.handshake_delivery, "capture_session", capture)
    _REQUEST.set(caller)
    BackgroundWork().run(nothing())
    await _settle()
    assert kept == [caller]


async def test_work_handed_in_while_closed_is_closed_unstarted() -> None:
    async def nothing() -> None:
        return None

    work = BackgroundWork()
    work.close()
    coroutine = nothing()
    work.run(coroutine)
    assert inspect.getcoroutinestate(coroutine) == inspect.CORO_CLOSED
    work.open()
    assert not work.closed


async def test_work_still_runs_and_the_failure_is_logged_when_keeping_its_caller_fails(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Keeping the caller is a convenience: its failure must not drop the refresh."""
    ran: list[str] = []

    async def broken(_session: object) -> None:
        msg = "capture broke"
        raise ValueError(msg)

    async def work() -> None:
        ran.append("work")

    monkeypatch.setattr(PROCESS_SESSION.handshake_delivery, "capture_session", broken)
    monkeypatch.setattr(
        f"{_HERE}.get_context", lambda: SimpleNamespace(session=object())
    )
    with caplog.at_level(logging.WARNING, logger=_HERE):
        BackgroundWork().run(work())
        await _settle()
    assert ran == ["work"]
    assert "capture broke" in _logged_here(caplog)


async def test_work_that_fails_in_the_background_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No caller awaits background work: its failure is logged, not lost."""

    async def failing() -> None:
        msg = "refresh broke"
        raise ValueError(msg)

    with caplog.at_level(logging.WARNING, logger=_HERE):
        BackgroundWork().run(failing())
        await _settle()
    assert "refresh broke" in _logged_here(caplog)


async def test_the_failure_line_names_the_work_that_failed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A log that keeps only messages still says which work failed."""

    async def refresh_the_wall() -> None:
        msg = "broke"
        raise ValueError(msg)

    with caplog.at_level(logging.WARNING, logger=_HERE):
        BackgroundWork().run(refresh_the_wall())
        await _settle()
    messages = [r.getMessage() for r in caplog.records if r.name == _HERE]
    assert any("refresh_the_wall" in message for message in messages), messages


async def test_a_close_cancels_work_still_running() -> None:
    gate = asyncio.Event()
    finished: list[str] = []

    async def waiting() -> None:
        await gate.wait()
        finished.append("work")

    work = BackgroundWork()
    work.run(waiting())
    await _settle()
    work.close()
    gate.set()
    await _settle()
    assert finished == []


async def test_cancelled_work_is_not_logged_as_a_failure(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = asyncio.Event()

    async def waiting() -> None:
        await gate.wait()

    work = BackgroundWork()
    with caplog.at_level(logging.WARNING, logger=_HERE):
        work.run(waiting())
        await _settle()
        work.cancel()
        await _settle()
    assert _logged_here(caplog) == ""
