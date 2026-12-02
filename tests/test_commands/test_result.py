"""A command result's notes: listed apart from its text, or none."""

from __future__ import annotations

import pytest

from biff.commands._result import CommandResult


def test_notes_listed_in_the_data_are_returned_in_order() -> None:
    result = CommandResult(text="t a b", json_data={"notes": ["a", "b"]})
    assert result.notes == ("a", "b")


@pytest.mark.parametrize(
    "data",
    [None, {"ended": True}, {"notes": "not a list"}, ["notes"]],
    ids=["no-data", "older-biffd", "malformed", "not-a-dict"],
)
def test_a_result_that_lists_no_notes_has_none(data: object) -> None:
    assert CommandResult(text="t", json_data=data).notes == ()
