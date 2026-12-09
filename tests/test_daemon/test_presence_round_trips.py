"""Registering and ending a session spend as few relay round trips as they can.

On a relay 700 ms away every request costs about a second, so requests that do
not depend on one another run together, and a write that nothing needs is not
made.  Each request here is held for a moment so that overlap can be counted.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from biff.daemon.presence import PresenceRow
from biff.daemon.row_age import RowAge
from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.session_routing import SessionRouting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import pytest

_CONFIG = BiffConfig(user="kai", repo_name="_test-presence-round-trips")
_ROUTING = SessionRouting("33333333-3333-4333-8333-333333333333", role="cli")
_HELD: Final = 0.05


class Overlap:
    """Counts how many of the requests it wraps are in flight at once."""

    def __init__(self) -> None:
        self._running = 0
        self.peak = 0
        self.calls = 0

    def around[**P, R](
        self, request: Callable[P, Awaitable[R]]
    ) -> Callable[P, Awaitable[R]]:
        """Return *request* held for a moment, counted while it is in flight."""

        async def held(*args: P.args, **kwargs: P.kwargs) -> R:
            self.calls += 1
            self._running += 1
            self.peak = max(self.peak, self._running)
            try:
                await asyncio.sleep(_HELD)
                return await request(*args, **kwargs)
            finally:
                self._running -= 1

        return held


async def test_a_new_row_its_hint_and_its_login_are_written_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay = LocalRelay(tmp_path)
    writes = Overlap()
    for name in ("update_session", "set_session_tty_hint", "append_wtmp"):
        monkeypatch.setattr(relay, name, writes.around(getattr(relay, name)))

    await PresenceRow(relay, _CONFIG, _ROUTING, "/work").ensure()

    assert (writes.calls, writes.peak) == (3, 3)


async def test_the_command_that_opened_a_session_does_not_rewrite_a_row_just_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay = LocalRelay(tmp_path)
    beats = Overlap()
    monkeypatch.setattr(relay, "heartbeat", beats.around(relay.heartbeat))
    presence = PresenceRow(relay, _CONFIG, _ROUTING, "/work")
    await presence.ensure()

    await presence.touch(opened=True)

    assert beats.calls == 0


async def test_the_command_that_opened_a_session_long_after_the_row_counts_as_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay = LocalRelay(tmp_path)
    beats = Overlap()
    monkeypatch.setattr(relay, "heartbeat", beats.around(relay.heartbeat))
    monkeypatch.setattr(RowAge, "FRESH_SECONDS", 0.0)
    presence = PresenceRow(relay, _CONFIG, _ROUTING, "/work")
    await presence.ensure()

    await presence.touch(opened=True)

    assert beats.calls == 1


async def test_the_command_that_opened_a_session_on_an_old_row_counts_as_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay = LocalRelay(tmp_path)
    await PresenceRow(relay, _CONFIG, _ROUTING, "/work").ensure()
    beats = Overlap()
    monkeypatch.setattr(relay, "heartbeat", beats.around(relay.heartbeat))
    presence = PresenceRow(relay, _CONFIG, _ROUTING, "/work")
    await presence.ensure()  # finds the row: refreshes liveness, writes no new row
    beats.calls = 0

    await presence.touch(opened=True)

    assert beats.calls == 1


async def test_a_touch_always_counts_as_activity_even_on_a_row_just_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    relay = LocalRelay(tmp_path)
    beats = Overlap()
    monkeypatch.setattr(relay, "heartbeat", beats.around(relay.heartbeat))
    presence = PresenceRow(relay, _CONFIG, _ROUTING, "/work")
    await presence.ensure()

    await presence.touch()

    assert beats.calls == 1
