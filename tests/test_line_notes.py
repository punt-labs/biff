"""Every surface tells a person the same thing about each line they sent.

The agent's ``talk_read`` text, the terminal's talk view and the notes a talk
or an end reply carries differ only in how they mark a warning and make a
remote name safe; the sentence after the mark is one wording per outcome.
"""

from __future__ import annotations

import re
from typing import get_args

import pytest

from biff.commands.cli_talk_view import TalkView
from biff.daemon.operations.talk_read import TalkReadout
from biff.wire.line_notes import LineNotes
from biff.wire.line_report import LineOutcome, LineReport
from biff.wire.talk_reading import TalkReading, TalkStanding
from biff.wire.talk_types import AgentDrain
from tests._reading import quiet_reading

_MARK = re.compile(r"^(⚠ |Warning: )")


def _sentence(note: str) -> str:
    """Return *note* without its warning mark, its first letter in capitals."""
    bare = _MARK.sub("", note)
    return bare[:1].upper() + bare[1:]


def _report(
    outcome: str, *, line: str = "hi", partner: str = "eric:tty2"
) -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": partner, "outcome": outcome}
    )


def _agent(reading: TalkReading) -> list[str]:
    readout = TalkReadout(
        AgentDrain(messages=(), pending={}),
        standing=TalkStanding(phase=reading.phase, peer=reading.peer),
        reports=reading.reports,
        waiting=reading.waiting,
    )
    lines = readout.text().split("\n")[1:]
    # A live talk ends the text with its standing line, which is not a line note.
    if reading.phase == "idle":
        return lines
    assert lines[-1] == f"In a talk with {reading.peer}."
    return lines[:-1]


@pytest.mark.parametrize(
    "changed",
    [
        {"reports": (_report("sent", partner="kai:tty9"),)},
        {"reports": (_report("not_sent"),)},
        {"reports": (_report("maybe_sent"),)},
        {"reports": (_report("not_sent"),), "phase": "connected", "peer": "eric:tty2"},
    ],
    ids=["sent", "not_sent", "maybe_sent", "not_sent_live"],
)
def test_the_agent_and_the_terminal_say_the_same_thing(
    changed: dict[str, object],
) -> None:
    reading = quiet_reading(**changed)
    terminal = [_sentence(note) for note in TalkView.line_notes(reading)]
    agent = [_sentence(note) for note in _agent(reading)]
    assert terminal == agent


_SAID = {
    "sent": "Your line went to eric:tty2: hi",
    "not_sent": "⚠ Your line to eric:tty2 was not sent: hi",
    "maybe_sent": "⚠ Your line to eric:tty2 may not have been sent: hi",
}


def test_every_outcome_has_a_wording_here() -> None:
    assert set(_SAID) == set(get_args(LineOutcome.__value__))


@pytest.mark.parametrize("outcome", get_args(LineOutcome.__value__))
def test_each_outcome_has_one_wording_that_names_the_partner(outcome: str) -> None:
    assert LineNotes.for_agent().of(_report(outcome)) == _SAID[outcome]


@pytest.mark.parametrize("outcome", get_args(LineOutcome.__value__))
def test_the_agent_and_the_terminal_word_each_outcome_alike(outcome: str) -> None:
    reading = quiet_reading(reports=(_report(outcome, partner="kai:tty9"),))
    terminal = [_sentence(note) for note in TalkView.line_notes(reading)]
    assert terminal == [_sentence(note) for note in _agent(reading)]


def test_a_waiting_line_is_named_until_it_goes() -> None:
    reading = quiet_reading(phase="connected", peer="eric:tty2", waiting=("hi",))
    assert _agent(reading) == [
        "Your line to eric:tty2 has not gone yet; talk_read reports when it does: hi"
    ]
    assert TalkView.line_notes(reading) == [
        "Your line to eric:tty2 has not gone yet; it shows here when it does: hi"
    ]


def test_the_terminal_echoes_a_line_that_went_to_the_peer_it_shows() -> None:
    reading = quiet_reading(
        phase="connected", peer="eric:tty2", reports=(_report("sent"),)
    )
    assert TalkView.line_notes(reading) == ["you> hi"]


def test_a_remote_name_and_line_are_made_safe_to_show() -> None:
    report = _report("not_sent", line="a\x1b[2Jb", partner="e\x1b[31mric")
    note = LineNotes.for_terminal().of(report)
    assert "\x1b" not in note
    assert "\x1b" not in LineNotes.for_agent().of(report)


def test_an_end_names_its_lines_as_a_read_does() -> None:
    reports = (_report("not_sent"), _report("maybe_sent"))
    reading = quiet_reading(reports=reports)
    assert list(LineNotes.for_agent().of_all(reports)) == _agent(reading)


def test_a_reading_with_a_report_is_news_and_a_waiting_line_is_not() -> None:
    assert quiet_reading(reports=(_report("sent"),)).has_news
    assert not quiet_reading(phase="connected", waiting=("hi",)).has_news
