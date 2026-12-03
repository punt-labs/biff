"""A talk reply is read whole: biffd sends every field, so a missing one is refused."""

from __future__ import annotations

import pytest

from biff.cli_daemon_wire import WireResult
from biff.cli_talk_outcome import TalkEnded, TalkOutcome
from biff.unreadable_reply import UnreadableReplyError

_TALK: dict[str, object] = {
    "phase": "connected",
    "peer": "eric:tty2",
    "notes": ["held"],
    "joined": True,
}


def _wire(data: object) -> WireResult:
    return WireResult.model_validate({"data": data, "error": False, "text": "ok"})


def test_a_whole_talk_reply_is_read() -> None:
    outcome = TalkOutcome.of(_wire(_TALK))

    assert (outcome.phase, outcome.peer, outcome.notes, outcome.joined) == (
        "connected",
        "eric:tty2",
        ("held",),
        True,
    )


@pytest.mark.parametrize("missing", sorted(_TALK))
def test_a_talk_reply_missing_a_field_biffd_always_sends_is_refused(
    missing: str,
) -> None:
    data = {k: v for k, v in _TALK.items() if k != missing}

    with pytest.raises(UnreadableReplyError):
        TalkOutcome.of(_wire(data))


def test_a_talk_reply_with_no_data_is_refused() -> None:
    with pytest.raises(UnreadableReplyError):
        TalkOutcome.of(_wire(None))


def test_an_end_reply_without_notes_is_refused() -> None:
    with pytest.raises(UnreadableReplyError):
        TalkEnded.of(_wire({"ended": True}))


def test_an_end_reply_with_no_data_is_refused() -> None:
    with pytest.raises(UnreadableReplyError):
        TalkEnded.of(_wire(None))


def test_an_end_reply_carries_its_notes() -> None:
    ended = TalkEnded.of(_wire({"ended": True, "notes": ["n"]}))

    assert ended.notes == ("n",)
