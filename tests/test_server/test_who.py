"""The MCP ``who`` tool shows the human behind an agent on its own row."""

from __future__ import annotations

from pathlib import Path

from biff.models import BiffConfig
from tests._daemon_rig import DaemonRig, rig

__all__ = ["rig"]


async def _who(rig: DaemonRig, tmp_path: Path, launched_by: str) -> str:
    client = await rig.client(
        "claude",
        config=BiffConfig(
            user="claude",
            kind="agent",
            repo_name="_test-who",
            launched_by=launched_by,
            poll_interval=0.05,
        ),
        hostname="h",
        pwd="/p",
        unread_dir=tmp_path / "unread",
    )
    return await client.call("who")


async def test_who_shows_the_os_user_floor(rig: DaemonRig, tmp_path: Path) -> None:
    out = await _who(rig, tmp_path, "jim")
    assert "MGR" in out
    assert "jim" in out


async def test_who_without_any_candidate_has_no_column_and_no_error(
    rig: DaemonRig,
    tmp_path: Path,
) -> None:
    out = await _who(rig, tmp_path, "")
    assert "claude:" in out
    assert "MGR" not in out
