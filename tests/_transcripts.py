"""Saving a transcript for a test marked ``transcript``: one rule for every fixture."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

    from biff.testing import Transcript

__all__ = [
    "TRANSCRIPT_DIR",
    "save_if_marked",
    "save_transcript",
    "saved_transcripts",
    "transcript_filename",
]

TRANSCRIPT_DIR = Path(__file__).parent / "transcripts"


class _Test(Protocol):
    """What the saved-transcript rule reads of a pytest item."""

    @property
    def name(self) -> str:
        """The test's name, parameters included."""
        ...

    def get_closest_marker(self, name: str) -> object | None:
        """Return the marker called *name* on the test, or ``None``."""
        ...


def transcript_filename(test_name: str) -> str:
    """Return the file name a test's transcript is saved under."""
    return f"{test_name.replace('[', '_').replace(']', '')}.txt"


def save_transcript(transcript: Transcript, test_name: str, directory: Path) -> Path:
    """Write *transcript* under *directory*, named for the test, and return the path."""
    directory.mkdir(exist_ok=True)
    path = directory / transcript_filename(test_name)
    path.write_text(transcript.render())
    return path


def save_if_marked(
    transcript: Transcript, test: _Test, directory: Path | None = None
) -> Path | None:
    """Save *transcript* when *test* is marked ``transcript`` and made calls.

    ``None`` is the answer for an unmarked test or an empty transcript: nothing
    was due.  *directory* defaults to ``tests/transcripts``.
    """
    if test.get_closest_marker("transcript") and transcript.entries:
        return save_transcript(transcript, test.name, directory or TRANSCRIPT_DIR)
    return None


@pytest.fixture
def saved_transcripts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, request: pytest.FixtureRequest
) -> Iterator[Path]:
    """Point the saved-transcript rule at a private directory, and check it.

    Request it before the fixture under test: it is torn down after that fixture,
    so it sees what teardown saved.  A marked test must leave exactly its own
    transcript there; an unmarked one must leave nothing.
    """
    where = tmp_path / "transcripts"
    monkeypatch.setattr("tests._transcripts.TRANSCRIPT_DIR", where)
    yield where
    node = cast("pytest.Item", request.node)  # pyright: ignore[reportUnknownMemberType]
    marked = node.get_closest_marker("transcript")
    want = [transcript_filename(node.name)] if marked else []
    found = sorted(p.name for p in where.iterdir()) if where.exists() else []
    assert found == want
