"""What one ``talk_read`` drained: read strictly, and news told from standing."""

from __future__ import annotations

import pytest

from biff.wire.talk_reading import TalkReading
from biff.wire.unreadable_reply import UnreadableReplyError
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
        {"reports": [{"line": "hi", "partner": "eric:tty2", "outcome": "sent"}]},
        {"reports": [{"line": "hi", "partner": "eric:tty2", "outcome": "not_sent"}]},
        {"reports": [{"line": "hi", "partner": "eric:tty2", "outcome": "maybe_sent"}]},
        {"dropped": 1},
        {"accept_published": False},
    ],
    ids=["lines", "ended", "sent", "not_sent", "maybe_sent", "dropped", "unjoined"],
)
def test_a_reading_that_took_a_report_has_news(changed: dict[str, object]) -> None:
    """Each of these is reported once: a listen that took it must return it."""
    assert quiet_reading(**changed).has_news


@pytest.mark.parametrize(
    "changed",
    [
        {"waiting": ["hi"], "phase": "connected", "peer": "eric:tty2"},
        {"phase": "connected", "peer": "eric:tty2"},
        {"ready": False},
    ],
    ids=["waiting", "connected", "not_ready"],
)
def test_where_a_talk_stands_is_not_news(changed: dict[str, object]) -> None:
    """A line still waiting is named again by every read until it goes."""
    assert not quiet_reading(**changed).has_news
