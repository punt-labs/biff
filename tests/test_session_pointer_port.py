"""Tests for ``biff.wire.session_pointer_port``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.wire.session_pointer import CurrentPointer
from biff.wire.session_pointer_port import SessionPointer

if TYPE_CHECKING:
    from pathlib import Path


class TestSessionPointer:
    def test_the_filesystem_pointer_defines_what_the_port_asks_for(self) -> None:
        asked = {n for n, v in vars(SessionPointer).items() if callable(v)}
        asked -= {n for n in asked if n.startswith("_")}
        assert asked == {"read", "write"}
        assert asked - set(dir(CurrentPointer)) == set()

    def test_a_pointer_written_through_the_port_reads_back(
        self, tmp_path: Path
    ) -> None:
        pointer: SessionPointer = CurrentPointer(tmp_path / "current")
        repo = tmp_path / "repo"
        repo.mkdir()
        assert pointer.read(repo) is None
        pointer.write(repo, "cli-0123456789abcdef")
        assert pointer.read(repo) == "cli-0123456789abcdef"
