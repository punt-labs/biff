"""Tests for counting a request as session activity."""

from __future__ import annotations

import logging
from typing import cast

import pytest

from biff.daemon.operations.activity_count import count_activity
from biff.daemon.operations.sessions import Session


class _Session:
    def __init__(self, error: Exception | None = None) -> None:
        self.touched = 0
        self._error = error

    async def touch(self) -> None:
        self.touched += 1
        if self._error is not None:
            raise self._error


async def test_counts_the_request_on_the_session() -> None:
    session = _Session()
    await count_activity(cast("Session", session))
    assert session.touched == 1


async def test_a_relay_error_is_logged_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = _Session(OSError("relay down"))
    with caplog.at_level(
        logging.WARNING, logger="biff.daemon.operations.activity_count"
    ):
        await count_activity(cast("Session", session))
    assert "could not count a request as activity: relay down" in caplog.text


async def test_a_bug_in_touch_still_raises() -> None:
    with pytest.raises(RuntimeError, match="bug"):
        await count_activity(cast("Session", _Session(RuntimeError("bug"))))
