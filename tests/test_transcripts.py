"""Transcripts are saved once, by one rule, for the integration and rig fixtures."""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.testing import Transcript
from tests._transcripts import save_if_marked, save_transcript

if TYPE_CHECKING:
    from pathlib import Path


class _Marked:
    def __init__(self, name: str, *, marked: bool) -> None:
        self.name = name
        self._marked = marked

    def get_closest_marker(self, name: str) -> object | None:
        return object() if self._marked and name == "transcript" else None


def _used() -> Transcript:
    t = Transcript(title="")
    t.add("plan", {"message": "hello there"}, "ok", user="kai")
    return t


def test_a_saved_transcript_is_named_for_its_test(tmp_path: Path) -> None:
    path = save_transcript(_used(), "test_it[a]", tmp_path / "out")

    assert (path.name, "hello there" in path.read_text()) == ("test_it_a.txt", True)


def test_a_marked_test_saves_its_transcript(tmp_path: Path) -> None:
    saved = save_if_marked(_used(), _Marked("a[1]", marked=True), tmp_path)

    assert saved == tmp_path / "a_1.txt"


def test_an_unmarked_test_saves_nothing(tmp_path: Path) -> None:
    saved = save_if_marked(_used(), _Marked("b", marked=False), tmp_path)

    assert (saved, list(tmp_path.iterdir())) == (None, [])


def test_a_marked_test_that_made_no_calls_saves_nothing(tmp_path: Path) -> None:
    saved = save_if_marked(Transcript(title=""), _Marked("c", marked=True), tmp_path)

    assert (saved, list(tmp_path.iterdir())) == (None, [])
