"""``RefusalError.place_of`` names a failure's kind and place, never its text."""

from __future__ import annotations

import pytest

from biff.daemon.domain.refusal import RefusalError


def _fail() -> None:
    msg = "relay nats://user:secret@host is down"
    raise ValueError(msg)


def test_the_place_names_the_kind_and_the_raising_line_not_the_text() -> None:
    with pytest.raises(ValueError, match="secret") as raised:
        _fail()
    place = RefusalError.place_of(raised.value)

    assert place.startswith("ValueError at ")
    assert "test_refusal_place.py:" in place
    assert "secret" not in place


def test_a_failure_that_was_never_raised_has_no_place() -> None:
    assert RefusalError.place_of(KeyError("k")) == "KeyError at an unknown place"
