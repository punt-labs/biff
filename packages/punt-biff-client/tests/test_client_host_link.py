"""HostLink builds the client's connector and nudge for one run directory."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.client.host import HostConnector
from biff.client.host_link import HostLink
from biff.client.nudge import DaemonNudge, DaemonPortFileError
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from pathlib import Path


def test_the_connector_is_a_host_connector(tmp_path: Path) -> None:
    assert isinstance(HostLink.connector(RunDir(tmp_path / "run")), HostConnector)


def test_the_nudge_is_a_daemon_nudge(tmp_path: Path) -> None:
    run_dir = RunDir(tmp_path / "run")
    run_dir.write_port(1)
    assert isinstance(HostLink().nudge(run_dir), DaemonNudge)


def test_a_corrupt_port_file_stops_the_nudge(tmp_path: Path) -> None:
    run_dir = RunDir(tmp_path / "run")
    run_dir.ensure()
    run_dir.port_path.write_text("not a port\n")
    with pytest.raises(DaemonPortFileError, match=r"serve\.port"):
        HostLink().nudge(run_dir)
