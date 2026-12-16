"""Whether a talk frame reached the connection, and how a failed send is worded."""

from __future__ import annotations

from biff.daemon.domain.talk_handoff import Handoff


def test_a_new_handoff_has_not_reached_the_connection() -> None:
    assert not Handoff().marked


def test_marking_records_that_the_frame_was_handed_over() -> None:
    handoff = Handoff()
    handoff.mark()
    assert handoff.marked


def test_a_wanted_frame_is_handed_over() -> None:
    handoff = Handoff(lambda: True)
    assert handoff.hand_over()
    assert handoff.marked


def test_a_frame_no_longer_wanted_is_never_handed_over() -> None:
    handoff = Handoff(lambda: False)
    assert not handoff.hand_over()
    assert not handoff.marked


def test_a_failure_without_traceback_has_an_unknown_source() -> None:
    assert Handoff.failure(OSError("private-login private-payload")) == (
        "step=unknown error=OSError source=unknown"
    )
