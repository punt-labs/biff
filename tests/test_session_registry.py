"""Tests for ResumableName: the alias a session claims on the relay.

The resume-hint paths are covered through ``PresenceRow`` in
``tests/test_daemon/test_presence_reclaim.py``; these cover the class directly.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.daemon.operations.session_registry import ResumableName
from biff.relay import LocalRelay

if TYPE_CHECKING:
    from pathlib import Path

_KEY = "kai:2f5a1c3e-1b2d-4e5f-8a9b-0c1d2e3f4a5b"
_HEX = "2f5a1c3e-1b2d-4e5f-8a9b-0c1d2e3f4a5b"


async def test_a_fresh_session_takes_the_lowest_free_alias(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    assert await ResumableName(relay, "kai", _HEX, _KEY).claim() == "tty1"


async def test_an_explicit_name_is_claimed(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    claimed = await ResumableName(relay, "kai", _HEX, _KEY).claim("tty7")
    assert claimed == "tty7"


async def test_an_explicit_name_that_is_taken_raises(tmp_path: Path) -> None:
    relay = LocalRelay(tmp_path)
    assert await relay.reserve_tty_name("kai", "tty7", "kai:other-session-id")
    with pytest.raises(ValueError, match="tty7"):
        await ResumableName(relay, "kai", _HEX, _KEY).claim("tty7")
