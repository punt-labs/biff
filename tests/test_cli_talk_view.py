"""The terminal rendering of talk: ANSI lines, banners, the timestamp toggle.

The protocol state machine is covered by ``tests/test_talk_state.py`` and the
daemon methods by ``tests/test_daemon/test_talk.py``.  These tests cover how a
``talk_read`` reading is drawn: colour, wrapping, neutralised escapes, and the
once-only announcement of an invite.
"""

from __future__ import annotations

import re
from typing import Literal

import pytest

from biff.commands.cli_talk_view import TalkView
from biff.commands.repl_display import ReplDisplay
from biff.wire.line_report import LineReport
from biff.wire.talk_reading import TalkReading
from biff.wire.talk_types import TalkNotification
from biff.wire.talk_wire import WireInvite, WireMessage
from biff.wire.unreadable_reply import UnreadableReplyError
from tests._reading import quiet_reading

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _strip_ansi(s: str) -> str:
    """Drop SGR colour codes so plain layout can be asserted."""
    return _ANSI.sub("", s)


def _message(
    kind: Literal["message", "end"],
    nfrom: str = "eric",
    nfrom_tty: str = "tty2",
    body: str = "",
) -> WireMessage:
    """A message as biffd sends it: the label is neutralised by the daemon."""
    notif = TalkNotification(
        ntype=kind, nfrom=nfrom, nfrom_tty=nfrom_tty, nfrom_key="", nto="", nbody=body
    )
    return WireMessage(kind=kind, label=notif.sender_label, body=body)


def _invite(user: str = "eric", tty: str = "tty2") -> WireInvite:
    return WireInvite.model_validate(
        {
            "from": user,
            "tty": tty,
            "label": f"{user}:{tty}",
            "accept": f"talk {user}:{tty}",
            "key": f"{user}:{tty}-key",
        }
    )


def _reading(
    messages: tuple[WireMessage, ...] = (), invites: tuple[WireInvite, ...] = ()
) -> TalkReading:
    return quiet_reading(messages=messages, invites=invites)


def _view(*, stamped: bool = False) -> TalkView:
    display = ReplDisplay()
    display.set_timestamps(on=stamped)
    return TalkView(display)


class TestConversation:
    def test_empty(self) -> None:
        assert _view().conversation(()) == []

    def test_message_conversation_style(self) -> None:
        lines = _view().conversation((_message("message", body="hello there"),))
        assert len(lines) == 1
        assert "▶  eric:tty2  hello there" in lines[0]
        assert "\033[36m" in lines[0]  # cyan
        assert "📞" not in lines[0]

    def test_message_without_tty(self) -> None:
        lines = _view().conversation((_message("message", nfrom_tty="", body="hi"),))
        assert "▶  eric  hi" in lines[0]

    def test_control_only_body_renders_fallback(self) -> None:
        # A body empty only after neutralisation still arrived: the reader sees
        # an explanatory fallback line, not silence.
        lines = _view().conversation((_message("message", body="\x00\x1b\x07"),))
        assert len(lines) == 1
        assert "no printable text" in lines[0]

    def test_long_message_wraps_with_aligned_continuation(self) -> None:
        body = ("word " * 30).strip()  # far wider than the 80-column table
        lines = _view().conversation((_message("message", body=body),))
        assert len(lines) > 1
        assert "▶  eric:tty2  " in lines[0]
        assert "▶" not in _strip_ansi(lines[1])
        assert _strip_ansi(lines[1]).startswith("   ")

    def test_empty_body_message_not_formatted(self) -> None:
        assert _view().conversation((_message("message", body=""),)) == []

    def test_end_renders_hangup(self) -> None:
        lines = _view().conversation((_message("end"),))
        assert len(lines) == 1
        assert "ended the conversation" in lines[0]
        assert "eric:tty2" in lines[0]
        assert "\033[2m" in lines[0]  # dim

    def test_end_without_tty(self) -> None:
        lines = _view().conversation((_message("end", nfrom_tty=""),))
        assert "eric has ended" in lines[0]

    def test_mixed_message_and_end(self) -> None:
        lines = _view().conversation((_message("message", body="bye"), _message("end")))
        assert len(lines) == 2
        assert "bye" in lines[0]
        assert "ended the conversation" in lines[1]

    def test_no_timestamp_when_display_off(self) -> None:
        lines = _view().conversation((_message("message", body="hi"),))
        assert re.search(r"\[\d{2}:\d{2}\]", lines[0]) is None

    def test_timestamp_prefix_when_display_on(self) -> None:
        lines = _view(stamped=True).conversation((_message("message", body="hello"),))
        assert re.search(r"▶  \[\d{2}:\d{2}\] eric:tty2  hello", lines[0]) is not None

    def test_escape_injection_in_body_neutralized(self) -> None:
        body = "clear\x1b[2Jme\x1b]0;pwned\x07"
        lines = _view().conversation((_message("message", body=body),))
        assert "\x1b[2J" not in lines[0]
        assert "\x1b]0;" not in lines[0]
        assert "\x07" not in lines[0]
        assert "clear[2Jme]0;pwned" in lines[0]

    def test_escape_injection_in_sender_neutralized(self) -> None:
        lines = _view().conversation(
            (_message("message", nfrom="e\x1b[2Jvil", body="hi"),)
        )
        assert "\x1b[2J" not in lines[0]
        assert "e[2Jvil:tty2  hi" in lines[0]


class TestBanners:
    def test_empty(self) -> None:
        assert _view().banners(_reading()) == []

    def test_invite_renders_talk_idiom(self) -> None:
        lines = _view().banners(_reading(invites=(_invite(),)))
        assert len(lines) == 1
        assert "▶  eric:tty2  wants to talk — talk eric:tty2 to accept" in lines[0]
        assert "📞" not in lines[0]
        assert "\033[1;33m" in lines[0]  # yellow

    def test_an_invite_is_announced_once_while_it_stays_pending(self) -> None:
        view = _view()
        reading = _reading(invites=(_invite(),))
        assert len(view.banners(reading)) == 1
        assert view.banners(reading) == []

    def test_an_invite_answered_and_sent_again_is_announced_again(self) -> None:
        view = _view()
        view.banners(_reading(invites=(_invite(),)))
        view.banners(_reading())  # answered or withdrawn: no longer pending
        assert len(view.banners(_reading(invites=(_invite(),)))) == 1

    def test_invites_with_no_acceptable_address_are_each_announced_without_a_blank(
        self,
    ) -> None:
        """Two senders `talk` cannot address: neither hides the other."""
        view = _view()
        first = WireInvite.model_validate(
            {
                "from": "J F",
                "tty": "tty1",
                "label": "J F:tty1",
                "accept": None,
                "key": "k1",
            }
        )
        second = WireInvite.model_validate(
            {
                "from": "a@b",
                "tty": "tty2",
                "label": "a@b:tty2",
                "accept": None,
                "key": "k2",
            }
        )

        lines = view.banners(_reading(invites=(first, second)))
        text = _strip_ansi("\n".join(lines))

        assert len(lines) == 2
        assert ("J F" in text, "a@b" in text) == (True, True)
        assert "run who" in text
        assert " to accept" not in text.replace("accepts", "")

    def test_message_shows_sender_prefix(self) -> None:
        lines = _view().banners(_reading((_message("message", body="hi there"),)))
        assert len(lines) == 1
        assert "eric:tty2" in lines[0]
        assert "hi there" in lines[0]
        assert "\033[1;33m" in lines[0]  # yellow, not the conversation's cyan

    def test_end_renders_nothing_at_an_idle_prompt(self) -> None:
        assert _view().banners(_reading((_message("end"),))) == []

    def test_control_only_body_renders_fallback(self) -> None:
        lines = _view().banners(_reading((_message("message", body="\x00\x1b\x07"),)))
        assert len(lines) == 1
        assert "no printable text" in lines[0]

    def test_banner_stamped_when_display_on(self) -> None:
        lines = _view(stamped=True).banners(
            _reading((_message("message", body="hi there"),))
        )
        pattern = r"▶  \[\d{2}:\d{2}\] eric:tty2  hi there"
        assert re.search(pattern, lines[0]) is not None

    def test_banner_escape_injection_neutralized(self) -> None:
        lines = _view().banners(_reading((_message("message", body="hi\x1b[2Jthere"),)))
        assert "\x1b[2J" not in lines[0]
        assert "hi[2Jthere" in lines[0]

    def test_an_invite_accept_command_cannot_inject_escapes(self) -> None:
        hostile = WireInvite.model_validate(
            {
                "from": "eric",
                "tty": "tty2",
                "label": "eric:tty2",
                "accept": "talk eric:tty2\x1b[2J",
                "key": "eric:k",
            }
        )
        lines = _view().banners(_reading(invites=(hostile,)))
        assert "\x1b[2J" not in lines[0]


class TestInvites:
    def test_only_invites_become_banners_while_waiting_for_an_accept(self) -> None:
        reading = _reading((_message("message", body="opening line"),), (_invite(),))
        lines = _view().invites(reading)
        assert len(lines) == 1
        assert "opening line" not in lines[0]


class TestDropped:
    def test_lost_lines_are_announced(self) -> None:
        reading = _reading().model_copy(update={"dropped": 3})
        lines = _view().banners(reading)
        assert len(lines) == 1
        assert "3 talk lines were lost" in lines[0]

    def test_nothing_is_said_when_nothing_was_lost(self) -> None:
        assert _view().dropped(_reading()) == []


def _report(line: str, outcome: str, partner: str = "eric") -> LineReport:
    return LineReport.model_validate(
        {"line": line, "partner": partner, "outcome": outcome}
    )


def test_a_line_that_went_to_the_peer_shown_echoes_as_typed() -> None:
    reading = _reading().model_copy(
        update={
            "reports": (_report("hello", "sent"),),
            "phase": "connected",
            "peer": "eric",
        }
    )
    assert TalkView.line_notes(reading) == ["you> hello"]


def test_a_line_that_went_to_an_earlier_partner_names_that_partner() -> None:
    reading = _reading().model_copy(
        update={
            "reports": (_report("old", "sent", "bob"),),
            "phase": "connected",
            "peer": "eric",
        }
    )
    assert TalkView.line_notes(reading) == ["Your line went to bob: old"]


@pytest.mark.parametrize(
    ("outcome", "warning"),
    [
        ("maybe_sent", "Warning: your line to eric may not have been sent: hello"),
        ("not_sent", "Warning: your line to eric was not sent: hello"),
    ],
)
def test_a_line_that_did_not_surely_go_is_a_warning_naming_its_partner(
    outcome: str, warning: str
) -> None:
    reading = _reading().model_copy(update={"reports": (_report("hello", outcome),)})
    assert TalkView.line_notes(reading) == [warning]


def test_a_line_not_there_yet_has_one_note() -> None:
    reading = _reading().model_copy(
        update={"waiting": ("hello",), "phase": "connected", "peer": "eric"}
    )
    assert TalkView.line_notes(reading) == [
        "Your line to eric has not gone yet; it shows here when it does: hello"
    ]


def test_an_idle_prompt_names_every_line_report() -> None:
    """A read at an idle prompt takes these out of biffd: it must show them."""
    reading = _reading().model_copy(
        update={
            "reports": (
                _report("went", "sent"),
                _report("lost", "maybe_sent"),
                _report("old", "not_sent", "bob"),
            ),
        }
    )
    shown = "\n".join(TalkView(ReplDisplay()).banners(reading))
    for line in ("went", "lost", "old"):
        assert line in shown


def test_an_unreadable_reading_with_biffd_text_shows_it_and_loses_nothing() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: hi\x1b[2J")
    complaint = TalkView.unreadable(error)
    assert complaint.startswith("cannot read it\n\n▶ eric: hi")
    assert "\x1b" not in complaint
    assert "may be lost" not in complaint


def test_an_unreadable_reading_without_biffd_text_says_lines_may_be_lost() -> None:
    complaint = TalkView.unreadable(UnreadableReplyError("cannot read it"))
    assert complaint == "cannot read it\n\nTalk lines biffd took may be lost."


def test_an_unreadable_reading_that_took_nothing_says_only_why() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "No pending talk activity.")
    assert TalkView.unreadable(error) == "cannot read it"


def test_a_reason_already_shown_leaves_only_what_biffd_took() -> None:
    error = UnreadableReplyError.carrying("cannot read it", "▶ eric: again")
    assert TalkView.unreadable(error, reason_shown=True) == "▶ eric: again"


@pytest.mark.parametrize(
    "standing",
    ["In a talk with eric:tty2.", "Invited eric:tty2; waiting for them to accept."],
)
def test_the_standing_line_is_never_shown_as_something_biffd_took(
    standing: str,
) -> None:
    quiet = f"No pending talk activity.\n{standing}"
    error = UnreadableReplyError.carrying("cannot read it", quiet)
    assert TalkView.unreadable(error) == "cannot read it"
    assert TalkView.unreadable(error, reason_shown=True) == ""
    taken = UnreadableReplyError.carrying("cannot read it", f"▶ eric: hi\n{quiet}")
    assert TalkView.unreadable(taken, reason_shown=True) == "▶ eric: hi"


def test_a_reason_already_shown_with_nothing_taken_says_nothing() -> None:
    for error in (
        UnreadableReplyError("cannot read it"),
        UnreadableReplyError.carrying("cannot read it", "No pending talk activity."),
    ):
        assert TalkView.unreadable(error, reason_shown=True) == ""
