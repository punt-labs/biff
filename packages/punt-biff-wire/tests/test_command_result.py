"""A command result's notes: listed apart from its text, or none."""

from __future__ import annotations

import pytest

from biff.wire.command_result import CommandResult


def test_notes_listed_in_the_data_are_returned_in_order() -> None:
    result = CommandResult(text="t a b", json_data={"notes": ["a", "b"]})
    assert result.notes == ("a", "b")


@pytest.mark.parametrize(
    "data",
    [None, {"ended": True}, ["notes"]],
    ids=["no-data", "older-biffd", "not-a-dict"],
)
def test_a_result_that_lists_no_notes_has_none(data: object) -> None:
    assert CommandResult(text="t", json_data=data).notes == ()


@pytest.mark.parametrize(
    "notes", [("a line",), "a line", [1]], ids=["tuple", "string", "not-text"]
)
def test_notes_that_are_not_a_list_of_text_are_refused(notes: object) -> None:
    with pytest.raises(TypeError, match="notes"):
        _ = CommandResult(text="t", json_data={"notes": notes}).notes
