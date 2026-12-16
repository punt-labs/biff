"""A talk reply is read whole: biffd sends every field, so a missing one is refused."""

from __future__ import annotations

import pytest

from biff.commands.cli_daemon_wire import WireResult
from biff.commands.cli_talk_outcome import TalkEnded, TalkOutcome
from biff.wire.unreadable_reply import UnreadableReplyError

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


@pytest.mark.parametrize("reply", [TalkOutcome, TalkEnded])
@pytest.mark.parametrize("data", [None, {"garbled": True}])
def test_a_refused_reply_still_names_what_biffd_took(
    reply: type[TalkOutcome] | type[TalkEnded], data: object
) -> None:
    """biffd took the first-line reports into the text; the refusal carries them."""
    note = "⚠ Your first line may not have reached them: hi"
    wire = WireResult.model_validate({"data": data, "error": False, "text": note})
    with pytest.raises(UnreadableReplyError) as caught:
        reply.of(wire)
    assert note in str(caught.value)
    assert "biff daemon restart" in str(caught.value)
