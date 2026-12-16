"""HostConnector keeps a slow service manager inside the caller's deadline."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

import pytest

from biff.client.host_link import HostLink
from biff.client.identity import ClientIdentity
from biff.client.nudge import DaemonNudge
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.run_dir_port import RunFiles

pytestmark = pytest.mark.host_connector

_SLOW = 3.0


def _slow_nudge(_link: HostLink, _run_dir: RunFiles) -> DaemonNudge:
    time.sleep(_SLOW)  # a service manager that does not answer
    raise AssertionError


def test_a_slow_service_manager_does_not_outlive_the_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(HostLink, "nudge", _slow_nudge)
    connector = HostLink.connector(RunDir(tmp_path / "run"))
    identity = ClientIdentity(client="hook", session_id="s1", cwd=str(tmp_path))

    async def attempt() -> None:
        async with asyncio.timeout(0.2):
            await connector.connect(identity)

    start = time.monotonic()
    with pytest.raises(TimeoutError):
        asyncio.run(attempt())

    assert time.monotonic() - start < _SLOW / 2


def _unstartable_nudge(_link: HostLink, _run_dir: RunFiles) -> DaemonNudge:
    msg = "biffd is not installed"
    raise ConnectionError(msg)


def test_a_biffd_that_cannot_start_is_a_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(HostLink, "nudge", _unstartable_nudge)
    connector = HostLink.connector(RunDir(tmp_path / "run"))
    identity = ClientIdentity(client="hook", session_id="s1", cwd=str(tmp_path))

    with caplog.at_level("WARNING"), pytest.raises(ConnectionError):
        asyncio.run(connector.connect(identity))

    assert "could not reach or start biffd" in caplog.text
