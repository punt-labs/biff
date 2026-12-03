"""An answer biffd sent but this client cannot read still names what biffd took."""

from __future__ import annotations

from biff.unreadable_reply import UnreadableReplyError


def test_the_error_carries_biffd_text_after_the_reason() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: hi")
    assert str(error) == "cannot read it\n\n▶ eric: hi"
    assert error.taken == "▶ eric: hi"


def test_with_no_text_the_error_is_the_reason_alone() -> None:
    assert str(UnreadableReplyError.carrying("cannot read it", "")) == "cannot read it"


def test_an_error_made_without_biffd_text_carries_none() -> None:
    assert UnreadableReplyError("cannot read it").taken == ""
