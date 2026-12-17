"""Presence rows of a local relay: the shared sessions file."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from biff.daemon.domain.relay_port import SESSION_TTL_SECONDS
from biff.relay import LocalRelay
from biff.wire.models import UserSession


@pytest.fixture
def relay(tmp_path: Path) -> LocalRelay:
    return LocalRelay(data_dir=tmp_path)


async def test_a_stored_session_is_read_back(relay: LocalRelay) -> None:
    await relay.update_session(UserSession(user="kai", tty="ab12", plan="ship"))
    session = await relay.get_session("kai:ab12")
    assert session is not None
    assert session.plan == "ship"


async def test_a_session_idle_past_the_ttl_is_gone(relay: LocalRelay) -> None:
    old = datetime.now(UTC) - timedelta(seconds=SESSION_TTL_SECONDS + 60)
    await relay.update_session(UserSession(user="kai", tty="ab12", last_active=old))
    assert await relay.get_session("kai:ab12") is None
    assert await relay.get_sessions() == []


async def test_a_deleted_session_is_gone(relay: LocalRelay) -> None:
    await relay.update_session(UserSession(user="kai", tty="ab12"))
    await relay.delete_session("kai:ab12")
    assert await relay.get_session("kai:ab12") is None


async def test_a_heartbeat_keeps_the_rest_of_the_row(relay: LocalRelay) -> None:
    await relay.update_session(UserSession(user="kai", tty="ab12", plan="ship"))
    await relay.heartbeat("kai:ab12")
    session = await relay.get_session("kai:ab12")
    assert session is not None
    assert session.plan == "ship"


async def test_a_heartbeat_for_a_missing_session_warns_once(
    relay: LocalRelay, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        await relay.heartbeat("kai:ab12")
        await relay.heartbeat("kai:ab12")
    assert caplog.text.count("Heartbeat found no session") == 1


async def test_a_heartbeat_warning_is_logged_under_the_relay_name(
    relay: LocalRelay, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.WARNING):
        await relay.heartbeat("kai:ab12")
    (record,) = caplog.records
    assert record.name == "biff.relay"


async def test_a_corrupt_sessions_file_reads_as_no_sessions(
    relay: LocalRelay, tmp_path: Path
) -> None:
    (tmp_path / "sessions.json").write_text("{not json")
    assert await relay.get_sessions() == []


async def test_a_corrupt_sessions_file_is_logged_under_the_relay_name(
    relay: LocalRelay, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "sessions.json").write_text("{not json")
    with caplog.at_level(logging.WARNING):
        await relay.get_sessions()
    (record,) = caplog.records
    assert record.name == "biff.relay"
