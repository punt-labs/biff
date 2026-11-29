"""The default suite starts no real ``biffd``, and notices when something does."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from biff.client.connection import ClientIdentity
from biff.client.host import HostConnector
from biff.run_dir import RunDir
from tests.conftest import biffd_children

if TYPE_CHECKING:
    from pathlib import Path

_IDLE = "import time; time.sleep(60)"


def test_a_test_starts_with_no_biffd_child() -> None:
    assert biffd_children() == []


def test_the_guard_sees_a_biffd_the_test_started() -> None:
    proc = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", _IDLE, "daemon", "serve", "--port", "0"]
    )
    try:
        assert [child.pid for child in biffd_children()] == [proc.pid]
    finally:
        proc.terminate()
        proc.wait(timeout=10)


async def test_a_client_that_would_start_biffd_only_reaches_a_running_one(
    tmp_path: Path,
) -> None:
    connector = HostConnector(RunDir(tmp_path / "run"))
    identity = ClientIdentity(client="hook", session_id="s1", cwd=str(tmp_path))

    with pytest.raises(ConnectionError):
        await connector.connect(identity)

    assert biffd_children() == []
