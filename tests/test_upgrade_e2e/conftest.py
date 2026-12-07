"""Two machines: one whose service ``PATH`` has ``gh``, one whose has none."""

from __future__ import annotations

import socket
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import pytest

from tests.test_upgrade_e2e.rig import UpgradeRig
from tests.test_upgrade_e2e.service import ServiceLaunch

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


@asynccontextmanager
async def _running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, gh_on_service_path: bool
) -> AsyncGenerator[UpgradeRig]:
    """Yield a machine with its biffd started from the service file's environment.

    The stub ``gh`` is first on every client's ``PATH`` (it stands in for
    ``/opt/homebrew/bin``).  It is on the service ``PATH`` only when asked, and no
    real ``gh`` ever is.
    """
    stub = tmp_path / "homebrew" / "bin"
    UpgradeRig.write_gh(stub)
    launch = ServiceLaunch.from_plist(
        tmp_path / "home",
        _free_port(),
        monkeypatch,
        gh_dir=stub if gh_on_service_path else None,
    )
    expected = str(stub / "gh") if gh_on_service_path else None
    assert launch.gh == expected, f"service PATH {launch.path}"
    machine = UpgradeRig(tmp_path, launch, gh_dir=stub)
    try:
        await machine.init_repo()
        await machine.start_daemon()
        yield machine
    finally:
        await machine.stop_daemon()


@pytest.fixture
async def rig_with_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[UpgradeRig]:
    """A machine whose biffd finds the stub ``gh`` through its service ``PATH``."""
    async with _running(tmp_path, monkeypatch, gh_on_service_path=True) as rig:
        yield rig


@pytest.fixture
async def rig_without_gh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncGenerator[UpgradeRig]:
    """A machine whose biffd has no ``gh`` on its service ``PATH``."""
    async with _running(tmp_path, monkeypatch, gh_on_service_path=False) as rig:
        yield rig
