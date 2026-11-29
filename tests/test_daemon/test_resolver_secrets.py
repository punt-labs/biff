"""A configuration failure biffd reports names the place and the reason, no value."""

from __future__ import annotations

import subprocess
from typing import TYPE_CHECKING, Final

import pytest

from biff.daemon.resolver import DiskResolver, ResolveError
from biff.frame_client import Hello

if TYPE_CHECKING:
    from pathlib import Path

_SECRET: Final = "SECRETTOKEN123"

# Each is a config.yaml a person could write while a token was in reach.
_BAD_CONFIGS: Final = {
    "yaml-syntax": f"relay:\n  token: {_SECRET}: oops\n",
    "url-not-a-string": f"relay:\n  url: [{_SECRET}]\n",
    "unknown-type": f"relay:\n  type: {_SECRET}\n",
}


def _hello(repo: Path) -> Hello:
    return Hello(
        mac="0" * 64, client="cli", session_id="s-config", cwd=str(repo), user="kai"
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "work" / "repo"
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)  # noqa: S603, S607
    (path / ".punt-labs" / "biff").mkdir(parents=True)
    return path


@pytest.mark.parametrize("name", list(_BAD_CONFIGS))
async def test_a_bad_config_is_refused_without_the_value_it_holds(
    name: str, repo: Path
) -> None:
    (repo / ".punt-labs" / "biff" / "config.yaml").write_text(_BAD_CONFIGS[name])

    with pytest.raises(ResolveError) as refused:
        await DiskResolver().resolve(_hello(repo))

    assert (_SECRET in str(refused.value), "config.yaml" in str(refused.value)) == (
        False,
        True,
    )
