"""The integration ``transcript`` fixture saves through the shared writer."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests._transcripts import saved_transcripts

if TYPE_CHECKING:
    from pathlib import Path

    from biff.testing import Transcript

__all__ = ["saved_transcripts"]


@pytest.mark.transcript
def test_a_marked_test_saves_through_the_shared_writer(
    saved_transcripts: Path, transcript: Transcript
) -> None:
    transcript.add("who", {}, "kai", user="kai")
    # saved_transcripts checks the file when the fixtures are torn down.
