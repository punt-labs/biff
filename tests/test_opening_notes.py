"""Every surface tells a person the same thing about their first lines.

The agent's ``talk_read`` text, the terminal's talk view and the notes a talk
or an end reply carries differ only in how they mark a warning; the sentence
after the mark is one wording, so a person never reads "opening line" in one
place and "first line" in another for the same fact.
"""

from __future__ import annotations

import re

import pytest

from biff.cli_talk_view import TalkView
from biff.commands.talk_read import TalkReadout
from biff.opening_notes import OpeningNotes
from biff.talk_opening import TalkOpening
from biff.talk_reading import TalkReading, TalkStanding
from biff.talk_types import AgentDrain
from tests._reading import quiet_reading

_MARK = re.compile(r"^(⚠ |Warning: )")


def _sentence(note: str) -> str:
    """Return *note* without its warning mark, its first letter in capitals."""
    bare = _MARK.sub("", note)
    return bare[:1].upper() + bare[1:]


def _agent(reading: TalkReading) -> list[str]:
    readout = TalkReadout(
        AgentDrain(messages=(), pending={}),
        standing=TalkStanding(phase=reading.phase, peer=reading.peer),
        opening_unsent=reading.opening_unsent,
        opening_sending=reading.opening_sending,
        opening_failed=reading.opening_failed,
        opening_unposted=reading.opening_unposted,
        opening_earlier=reading.opening_earlier,
        opening_earlier_unposted=reading.opening_earlier_unposted,
        opening_earlier_sent=reading.opening_earlier_sent,
        unsent=reading.unsent,
    )
    return readout.text().split("\n")[1:]


@pytest.mark.parametrize(
    "changed",
    [
        {"opening_unsent": True},
        {"opening_failed": ("hi",)},
        {"opening_failed": ("hi",), "phase": "connected", "peer": "eric:tty2"},
        {"opening_unposted": ("hi",)},
        {"opening_unposted": ("hi",), "phase": "connected", "peer": "eric:tty2"},
        {"opening_earlier": ("hi",)},
        {"opening_earlier_unposted": ("hi",)},
        {"opening_earlier_sent": ("hi",)},
        {"unsent": ("hi",)},
    ],
    ids=[
        "owed",
        "lost",
        "lost_live",
        "unposted",
        "unposted_live",
        "earlier",
        "earlier_unposted",
        "earlier_went",
        "unsent",
    ],
)
def test_the_agent_and_the_terminal_say_the_same_thing(
    changed: dict[str, object],
) -> None:
    reading = quiet_reading(**changed)
    terminal = [_sentence(note) for note in TalkView.opening(reading)]
    agent = [_sentence(note) for note in _agent(reading)]
    owed = "has not reached them yet"
    assert [n.split(";")[0] if owed in n else n for n in terminal] == [
        n.split(";")[0] if owed in n else n for n in agent
    ]


def test_an_end_names_a_lost_line_as_a_read_does() -> None:
    reading = quiet_reading(opening_failed=("hi",))
    assert list(OpeningNotes.for_agent().lost_lines(("hi",))) == _agent(reading)


def test_an_end_names_an_unposted_line_as_not_sent_never_as_lost() -> None:
    opening = TalkOpening()
    opening.hold("hi")
    opening.clear()
    notes = OpeningNotes.for_agent().left_by_end(opening)
    assert notes == ("⚠ Your first line was not sent: hi",)


def test_an_end_names_an_unposted_line_as_a_read_does() -> None:
    reading = quiet_reading(opening_unposted=("hi",))
    assert list(OpeningNotes.for_agent().not_sent_lines(("hi",))) == _agent(reading)


def test_an_earlier_talks_unposted_line_is_named_as_never_sent_to_its_partner() -> None:
    opening = TalkOpening()
    opening.hold("old")
    opening.clear()
    opening.start()
    notes = OpeningNotes.for_terminal().left_by_end(opening)
    assert notes == (
        "Warning: a first line from an earlier talk was not sent to its partner: old",
    )


def test_a_read_names_an_earlier_talks_unposted_line_as_never_sent() -> None:
    """The agent read and the terminal view, not only the next invite."""
    reading = quiet_reading(opening_earlier_unposted=("old",))
    for notes in (_agent(reading), list(TalkView.opening(reading))):
        assert any("was not sent to its partner: old" in n for n in notes), notes
        assert not any("may not have reached" in n for n in notes), notes
