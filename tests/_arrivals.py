"""The ``arrivals`` reply biffd gives a session with nothing waiting."""

from __future__ import annotations

from typing import Final

QUIET_ARRIVALS: Final[dict[str, object]] = {
    "mark": 0,
    "unread": 0,
    "wall": None,
    "invites": [],
    "talk_pending": 0,
    "talk_lines": 0,
    "mesg": True,
    "plan": "",
    "tty_name": "",
    "phase": "idle",
    "partner": "",
    "partner_tty": "",
    "user": "kai",
}
