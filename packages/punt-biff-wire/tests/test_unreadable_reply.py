"""An answer biffd sent but this client cannot read still names what biffd took."""

from __future__ import annotations

from biff.wire.unloggable import UnloggableError
from biff.wire.unreadable_reply import UnreadableReplyError


def test_the_error_carries_biffd_text_after_the_reason() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: hi")
    assert str(error) == "cannot read it\n\n▶ eric: hi"
    assert error.taken == "▶ eric: hi"


def test_with_no_text_the_error_is_the_reason_alone() -> None:
    assert str(UnreadableReplyError.carrying("cannot read it", "")) == "cannot read it"


def test_an_error_made_without_biffd_text_carries_none() -> None:
    assert UnreadableReplyError("cannot read it").taken == ""


def test_the_reason_is_the_message_without_biffd_text() -> None:
    assert UnreadableReplyError.carrying("cannot read it", "▶ eric: hi").reason == (
        "cannot read it"
    )
    assert UnreadableReplyError("garbled").reason == "garbled"


def test_a_log_carries_a_code_for_it_never_biffd_text() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: hi")

    assert "eric" not in UnloggableError.loggable(error)


def test_its_traceback_is_withheld_from_a_log() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: hi")

    assert UnloggableError.traceable(error) is None


def test_one_that_unwinds_another_failure_still_withholds_its_text() -> None:
    try:
        try:
            raise UnreadableReplyError.carrying("cannot read it", "▶ eric: hi")
        except UnreadableReplyError as inner:
            raise ValueError("later") from inner
    except ValueError as outer:
        assert "eric" not in UnloggableError.loggable(outer)
        assert UnloggableError.traceable(outer) is None
