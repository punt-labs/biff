"""The ``talk_read`` reply biffd gives a session with nothing to report."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from biff.talk_reading import TalkReading

if TYPE_CHECKING:
    from pydantic import JsonValue

QUIET_READING: Final[dict[str, JsonValue]] = {
    "lines": [],
    "messages": [],
    "invites": [],
    "ended": False,
    "accept_published": True,
    "opening": "",
    "opening_unsent": False,
    "opening_failed": [],
    "opening_unposted": [],
    "opening_earlier": [],
    "opening_earlier_unposted": [],
    "opening_earlier_sent": [],
    "unsent": [],
    "opening_sending": False,
    "dropped": 0,
    "ready": True,
    "phase": "idle",
    "peer": "",
}


def quiet_reading(**changed: object) -> TalkReading:
    """Return a reading with nothing to report, but for *changed*."""
    return TalkReading.model_validate({**QUIET_READING, **changed})
