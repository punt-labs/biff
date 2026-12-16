"""What biffd's resolver hands a session: roles, keys and activation of its checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.daemon.stores.disk_resolver import DiskResolver
from biff.wire.frame_client import Hello
from tests.git_checkout import make_repo, run_git

if TYPE_CHECKING:
    from pathlib import Path

_ORIGIN = "https://github.com/punt-labs/demo.git"
_TEAM = """\
name: crew
repositories:
  - punt-labs/demo
members:
  - identity: kai
    role: coo
"""


def _hello(repo: Path) -> Hello:
    return Hello(
        mac="0" * 64, client="cli", session_id="s-disk", cwd=str(repo), user="kai"
    )


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    path = tmp_path / "work" / "demo"
    path.mkdir(parents=True)
    make_repo(path)
    run_git(path, "remote", "add", "origin", _ORIGIN)
    (path / ".punt-labs" / "biff").mkdir(parents=True)
    (path / ".punt-labs" / "ethos" / "teams").mkdir(parents=True)
    (path / ".punt-labs" / "ethos" / "teams" / "crew.yaml").write_text(_TEAM)
    return path


async def test_the_resolved_session_reads_the_checkouts_team_files(
    repo: Path,
) -> None:
    resolved = await DiskResolver().resolve(_hello(repo))
    roles = [entry.role for entry in resolved.roles.roles_of("kai")]
    assert roles == ["coo"]


async def test_the_resolved_session_describes_the_checkouts_activation(
    repo: Path,
) -> None:
    resolved = await DiskResolver().resolve(_hello(repo))
    assert resolved.activation is not None
    assert resolved.activation.status().startswith("Biff checkout: off")
