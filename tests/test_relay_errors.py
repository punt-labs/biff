"""An unusable local relay directory is reported with its path, never a bare trace."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from biff.wire.models import BiffConfig
from tests._daemon_rig import DaemonRig, RigRepo, config, rig

__all__ = ["config", "rig"]

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory modes"
)


@pytest.fixture
def blocked(tmp_path: Path) -> Iterator[Path]:
    """A relay directory that cannot be created: its parent is read-only."""
    parent = tmp_path / "locked"
    parent.mkdir()
    parent.chmod(0o500)
    yield parent / "relay-key"
    parent.chmod(0o700)


async def test_biffd_reports_the_unusable_relay_path_in_one_line(
    rig: DaemonRig, blocked: Path
) -> None:
    repo = rig.resolver.add(RigRepo("blocked", "/work/blocked", blocked))
    kai = await rig.client(
        "kai", repo=repo, config=BiffConfig(user="kai", repo_name="blocked")
    )
    with pytest.raises(ToolError, match=str(blocked)) as caught:
        await kai.call("who")
    assert "\n" not in str(caught.value)
    assert "Permission denied" in str(caught.value)
    assert "cannot reach the relay" in str(caught.value)
    assert "check its permissions, or choose another relay in config" in str(
        caught.value
    )
