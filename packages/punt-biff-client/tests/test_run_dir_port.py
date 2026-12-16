"""Tests for ``biff.client.run_dir_port``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.client.run_dir_port import RunFiles
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from pathlib import Path


def _recorded_port(files: RunFiles) -> int:
    """Read the port the way the client does: only through the protocol."""
    return files.read_port()


class TestRunFiles:
    def test_the_run_directory_defines_what_the_port_asks_for(self) -> None:
        asked = {
            name
            for name, value in vars(RunFiles).items()
            if not name.startswith("_")
            and (callable(value) or isinstance(value, property))
        }
        assert asked == {"port_path", "read_port", "read_token"}
        assert asked - set(dir(RunDir)) == set()

    def test_a_port_recorded_in_the_run_directory_reads_back_through_the_port(
        self, tmp_path: Path
    ) -> None:
        run_dir = RunDir(tmp_path / "run")
        run_dir.ensure()
        run_dir.write_port(8424)
        assert _recorded_port(run_dir) == 8424
