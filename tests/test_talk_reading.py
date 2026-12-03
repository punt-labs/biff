"""What one ``talk_read`` drained: read strictly, and news told from standing."""

from __future__ import annotations

import pytest

from biff.talk_reading import TalkReading
from biff.unreadable_reply import UnreadableReplyError
from tests._reading import QUIET_READING, quiet_reading


def test_a_whole_talk_reading_is_read() -> None:
    assert TalkReading.parse(QUIET_READING, "").phase == "idle"


@pytest.mark.parametrize("missing", sorted(QUIET_READING))
def test_a_talk_reading_missing_a_field_biffd_always_sends_is_refused(
    missing: str,
) -> None:
    """A missing report would read as "nothing lost": refuse it instead."""
    data = {k: v for k, v in QUIET_READING.items() if k != missing}

    with pytest.raises(UnreadableReplyError, match="biff daemon restart"):
        TalkReading.parse(data, "")


def test_a_quiet_reading_has_no_news() -> None:
    assert not quiet_reading().has_news


@pytest.mark.parametrize(
    "changed",
    [
        {"lines": ["▶ eric: hi"]},
        {"ended": True},
        {"opening": "hi"},
        {"opening_failed": ["hi"]},
        {"opening_unposted": ["hi"]},
        {"opening_earlier": ["hi"]},
        {"opening_earlier_unposted": ["hi"]},
        {"opening_earlier_sent": ["hi"]},
        {"unsent": ["hi"]},
        {"dropped": 1},
        {"accept_published": False},
    ],
    ids=lambda changed: next(iter(changed)),
)
def test_a_reading_that_took_a_report_has_news(changed: dict[str, object]) -> None:
    """Each of these is reported once: a listen that took it must return it."""
    assert quiet_reading(**changed).has_news


@pytest.mark.parametrize(
    "changed",
    [
        {"opening_unsent": True},
        {"opening_sending": True},
        {"phase": "connected", "peer": "eric:tty2"},
        {"ready": False},
    ],
    ids=["opening_unsent", "opening_sending", "connected", "not_ready"],
)
def test_where_a_talk_stands_is_not_news(changed: dict[str, object]) -> None:
    """A line still owed is reported again by every read until it settles."""
    assert not quiet_reading(**changed).has_news
