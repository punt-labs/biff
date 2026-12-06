"""An unusable local relay directory is reported with its path, never a bare trace."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import pytest

from biff.cli_session import cli_session
from biff.config import ResolvedConfig
from biff.models import BiffConfig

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


async def test_cli_reports_one_line_not_a_traceback(
    blocked: Path, tmp_path: Path
) -> None:
    resolved = ResolvedConfig(
        config=BiffConfig(user="kai", repo_name="r"),
        data_dir=blocked,
        repo_common_root=tmp_path,
    )
    with (
        patch("biff.cli_session.load_cli_config", return_value=resolved),
        pytest.raises(ValueError, match=str(blocked)) as caught,
    ):
        async with cli_session():
            pass
    assert "\n" not in str(caught.value)
    assert "Permission denied" in str(caught.value)
    assert "permissions" in str(caught.value)
