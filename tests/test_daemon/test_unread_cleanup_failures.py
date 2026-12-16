"""A status file biffd cannot remove never keeps a session from ending."""

from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING, Final

import pytest

from tests.test_daemon.claude_seats import LoggingRelay, logging_relay, seat, until

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.test_daemon.conftest import Harness

_ = logging_relay  # the autouse fixture, imported so pytest finds it here

_SESSION: Final = "s-stuck"


def _is_a_directory(unread: Path) -> None:
    unread.mkdir(parents=True, exist_ok=True)
    (unread / f"{_SESSION}.json").mkdir()


def _not_a_directory(unread: Path) -> None:
    unread.parent.mkdir(parents=True, exist_ok=True)
    unread.write_text("a file where the directory should be")


def _not_permitted(unread: Path) -> None:
    unread.mkdir(parents=True, exist_ok=True)
    (unread / f"{_SESSION}.json").write_text("x")
    unread.chmod(0o500)  # files in it can be read, not removed


_FAILURES: Final = {
    "IsADirectoryError": _is_a_directory,
    "NotADirectoryError": _not_a_directory,
    "PermissionError": _not_permitted,
}


@pytest.fixture(params=list(_FAILURES))
def stuck(request: pytest.FixtureRequest, harness: Harness) -> Callable[[], None]:
    """Make the session's status file unremovable in one of three ways."""
    if request.param == "PermissionError" and os.geteuid() == 0:
        pytest.skip("root removes files whatever the directory mode")

    def arrange() -> None:
        _FAILURES[request.param](harness.unread_dir)

    return arrange


async def test_an_end_succeeds_and_forgets_the_session_when_a_file_cannot_go(
    harness: Harness, stuck: Callable[[], None], caplog: pytest.LogCaptureFixture
) -> None:
    s = await seat(harness, _SESSION)
    stuck()

    with caplog.at_level(logging.WARNING, logger="biff.daemon.stores.unread_files"):
        await s.client.request("end")

    harness.unread_dir.chmod(0o700) if harness.unread_dir.is_dir() else None
    assert (await s.row_present(), harness.daemon.status().sessions) == (False, ())
    assert any(_SESSION in r.getMessage() for r in caplog.records)


async def test_an_expiry_forgets_the_session_once_and_does_not_retry_forever(
    harness: Harness,
    stuck: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    s = await seat(harness, _SESSION)
    stuck()
    await s.client.close()  # a crash: no end is sent
    await until(lambda: harness.daemon.status().sessions[0].attached == 0)
    monkeypatch.setattr("biff.daemon.operations.session_sweep.RETENTION_SECONDS", 0.0)

    await harness.daemon._sweeper.sweep()
    harness.unread_dir.chmod(0o700) if harness.unread_dir.is_dir() else None

    logouts = [e.session_key for e in LoggingRelay.events if e.event == "logout"]
    assert (harness.daemon.status().sessions, logouts) == ((), [s.key])
