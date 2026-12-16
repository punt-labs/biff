"""Test relay with in-memory wtmp for ``last`` command tests.

``LocalRelay`` intentionally skips wtmp persistence. This subclass
adds in-memory storage so command tests can exercise the full
``last`` code path without NATS.
"""

from __future__ import annotations

from pathlib import Path
from typing import Self

from biff.relay import LocalRelay
from biff.wire.models import SessionEvent


class WtmpRelay(LocalRelay):
    """LocalRelay extended with in-memory wtmp storage."""

    _wtmp: list[SessionEvent]

    def __new__(cls, data_dir: Path) -> Self:
        self = super().__new__(cls, data_dir)
        self._wtmp = []
        return self

    async def append_wtmp(self, event: SessionEvent) -> None:
        self._wtmp.append(event)

    async def get_wtmp(
        self,
        *,
        user: str | None = None,
        count: int = 25,
    ) -> list[SessionEvent]:
        events = self._wtmp
        if user:
            events = [e for e in events if e.user == user]
        # Most recent first, like the real relay
        return sorted(events, key=lambda e: e.timestamp, reverse=True)[:count]

    async def last_session_repo(self, address: str) -> str | None:
        user, tty = address.split(":", 1)
        named = [e for e in self._wtmp if e.user == user and tty in (e.tty, e.tty_name)]
        return named[-1].repo if named else None
