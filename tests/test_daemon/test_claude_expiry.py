"""Retention ends a harness session nobody is attached to; a restart keeps it.

``docs/specs/claude-session-end.tex``: ``ExpireClaude`` (a dormant session aged to
retention ends like an own end), the retention obligations, ``shownDormant`` and
``DaemonRestart``.
"""

from __future__ import annotations

import logging
import os
import time
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.identity import ClientIdentity
from biff.daemon.stores.server import BiffDaemon
from tests.test_daemon.claude_seats import (
    ConsumingLogging,
    LoggingRelay,
    logging_relay,
    seat,
    until,
)
from tests.test_daemon.conftest import FakeResolver

if TYPE_CHECKING:
    from tests.test_daemon.conftest import Harness

_ = logging_relay


async def _sweep(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, retention: float
) -> None:
    monkeypatch.setattr(
        "biff.daemon.operations.session_sweep.RETENTION_SECONDS", retention
    )
    await harness.daemon._sweeper.sweep()


def _is_dormant(harness: Harness) -> bool:
    return harness.daemon.status().sessions[0].attached == 0


async def test_a_session_nobody_is_attached_to_expires_at_retention(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await seat(harness, "s-crashed")
    await s.client.close()  # a crash: the connection goes, no end is sent
    await until(lambda: _is_dormant(harness))
    await _sweep(harness, monkeypatch, 3600.0)
    assert await s.row_present() is True  # retention not yet spent
    await _sweep(harness, monkeypatch, 0.0)
    assert (await s.row_present(), await s.owner()) == (False, None)
    assert harness.daemon.status().sessions == ()
    logouts = [e.session_key for e in LoggingRelay.events if e.event == "logout"]
    assert logouts == [s.key]


@pytest.mark.parametrize("consuming", [False, True])
async def test_lost_worker_returns_only_its_mail_at_retention(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, *, consuming: bool
) -> None:
    """No SessionEnd: preserve an unconfirmed read and a later directed arrival."""
    if consuming:
        harness.factory.relay_type = ConsumingLogging
    lost = await seat(harness, "lost")
    sibling = await seat(harness, "sibling")
    sender = await harness.connect("sender", "eric", client="mcp")
    target = f"kai:{lost.tty}"
    await sender.request("write", to=target, message="before disconnect")
    await lost.client.request_held("read")
    await lost.client.close()
    await until(lambda: _is_dormant(harness))
    await sender.request("write", to=target, message="after disconnect")
    await _sweep(harness, monkeypatch, 3600.0)
    assert await lost.row_present()
    assert "disconnect" not in str(await sibling.client.request("read"))
    await _sweep(harness, monkeypatch, 0.0)
    await _sweep(harness, monkeypatch, 0.0)
    assert not await lost.row_present()
    assert await lost.owner() is None
    assert await sibling.row_present()
    assert await sibling.owner() == sibling.key
    assert "disconnect" not in str(await sender.request("read"))
    result = cast(
        "dict[str, list[dict[str, str]]]", await sibling.client.request("read")
    )
    assert sorted(row["body"] for row in result["data"]) == [
        "after disconnect",
        "before disconnect",
    ]
    assert "disconnect" not in str(await sibling.client.request("read"))


_SUFFIXES = (".json", ".nudged", ".active", ".polling")


def _leave_files(harness: Harness, session_id: str) -> list[str]:
    """Create the files a session's hook and server leave in the unread directory."""
    harness.unread_dir.mkdir(parents=True, exist_ok=True)
    for suffix in _SUFFIXES:
        (harness.unread_dir / f"{session_id}{suffix}").write_text("x")
    return sorted(p.name for p in harness.unread_dir.iterdir())


async def test_an_expired_session_takes_its_status_files_with_it(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Nothing else removes them once the session died without a SessionEnd."""
    s = await seat(harness, "s-killed")
    _leave_files(harness, "s-killed")
    other = _leave_files(harness, "s-someone-else")
    await s.client.close()  # kill -9: the connection goes, no hook ran
    await until(lambda: _is_dormant(harness))

    await _sweep(harness, monkeypatch, 0.0)

    kept = sorted(p.name for p in harness.unread_dir.iterdir())
    assert kept == [n for n in other if n.startswith("s-someone-else")]


async def test_retention_removes_plan_markers_untouched_for_that_long(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plan marker has no session record to expire with, so the sweep ages it."""
    plans = harness.unread_dir.parent / "plans"
    plans.mkdir(parents=True)
    (plans / "s-idle").write_text("old plan")
    (plans / "s-active").write_text("recent plan")
    two_hours_ago = time.time() - 7200
    os.utime(plans / "s-idle", (two_hours_ago, two_hours_ago))

    await _sweep(harness, monkeypatch, 3600.0)

    assert [p.name for p in plans.iterdir()] == ["s-active"]


async def test_an_unreadable_plans_directory_is_logged_and_the_next_sweep_runs(
    harness: Harness,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A listing failure must not end the periodic sweep task."""
    plans = harness.unread_dir.parent / "plans"
    plans.mkdir(parents=True)
    (plans / "s-idle").write_text("old plan")
    long_ago = time.time() - 7200
    os.utime(plans / "s-idle", (long_ago, long_ago))
    plans.chmod(0)
    try:
        with caplog.at_level(logging.WARNING):
            await _sweep(harness, monkeypatch, 3600.0)
        assert str(plans) in caplog.text
    finally:
        plans.chmod(0o700)

    await _sweep(harness, monkeypatch, 3600.0)

    assert list(plans.iterdir()) == []


async def test_a_session_with_a_connection_never_expires(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await seat(harness, "s-alive")
    await _sweep(harness, monkeypatch, 0.0)
    assert await s.row_present() is True
    assert len(harness.daemon.status().sessions) == 1


async def test_a_reattach_restarts_the_retention(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await seat(harness, "s-back")
    await s.client.close()
    await until(lambda: _is_dormant(harness))
    again = await harness.connect("s-back", "kai", client="mcp", main_agent_id="a1")
    await _sweep(harness, monkeypatch, 0.0)
    assert await s.row_present() is True
    await again.request("end")
    assert await s.row_present() is False


async def test_an_expiry_the_relay_refuses_is_tried_again_by_the_next_sweep(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await seat(harness, "s-flaky")
    await s.client.close()
    await until(lambda: _is_dormant(harness))
    real = LoggingRelay.delete_session
    failures = iter([ConnectionError("relay down")])

    async def flaky(self: LoggingRelay, session_key: str) -> None:
        if (exc := next(failures, None)) is not None:
            raise exc
        await real(self, session_key)

    monkeypatch.setattr(LoggingRelay, "delete_session", flaky)
    await _sweep(harness, monkeypatch, 0.0)
    assert len(harness.daemon.status().sessions) == 1  # the record stays
    await _sweep(harness, monkeypatch, 0.0)
    assert harness.daemon.status().sessions == ()
    assert await s.row_present() is False


async def test_a_reply_nobody_confirmed_is_not_shown_to_a_session_with_no_client(
    harness: Harness,
) -> None:
    harness.factory.relay_type = ConsumingLogging
    s = await seat(harness, "s-dormant")
    sender = await harness.connect("s-eric", "eric", client="mcp")
    await sender.request("write", to=f"kai:{s.tty}", message="held")
    await s.client.request_held("read")  # handed over, never confirmed
    await s.client.close()
    await until(lambda: _is_dormant(harness))
    again = await harness.connect("s-dormant", "kai", client="mcp", main_agent_id="a1")
    reply = cast("dict[str, list[dict[str, str]]]", await again.request("read"))
    assert [row["body"] for row in reply["data"]] == ["held"]  # still unread


@pytest.mark.parametrize("consuming", [False, True])
async def test_a_daemon_restart_keeps_the_mail_a_read_held(
    harness: Harness, *, consuming: bool
) -> None:
    harness.factory.relay_type = ConsumingLogging if consuming else LoggingRelay
    s = await seat(harness, "s-restart")
    sender = await harness.connect("s-eric", "eric", client="mcp")
    await sender.request("write", to=f"kai:{s.tty}", message="in flight")
    await s.client.request_held("read")
    await harness.daemon.stop()
    revived = BiffDaemon(
        run_dir=harness.run_dir,
        port=0,
        sessions=harness.sessions,
        relays=BiffDaemon.Relays(
            resolver=FakeResolver(harness.relays_dir), relay_factory=harness.factory
        ),
        timings=BiffDaemon.Timings(heartbeat_interval=0.05, poll_interval=0.02),
    )
    await revived.start()
    await revived.restored()
    try:
        # The session is restored from its record: dormant, before any hello.
        restored = {x.session_id: x.attached for x in revived.status().sessions}
        assert restored["s-restart"] == 0
        client = await DaemonClient.connect(
            run_dir=harness.run_dir,
            port=revived.port,
            identity=ClientIdentity(
                client="mcp",
                session_id="s-restart",
                main_agent_id="a1",
                cwd="/work/repo",
                user="kai",
            ),
        )
        reply = cast("dict[str, list[dict[str, str]]]", await client.request("read"))
        bodies = [row["body"] for row in reply["data"]]
        # A consuming relay gave the held batch up at fetch, so stopping files it
        # back; a relay that keeps mail never lost it.
        assert bodies == ["in flight"]
        await client.close()
    finally:
        await revived.stop()


async def test_an_expired_session_answers_end_with_a_refusal(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = await seat(harness, "s-gone")
    again = await harness.connect("s-gone", "kai", client="mcp", main_agent_id="a1")
    await s.client.close()
    await again.close()
    await until(lambda: _is_dormant(harness))
    await _sweep(harness, monkeypatch, 0.0)
    fresh = await harness.connect("s-gone", "kai", client="mcp", main_agent_id="a1")
    await fresh.request("end")  # a new session under the same id ends normally
    with pytest.raises(DaemonError):
        await fresh.request("read")
