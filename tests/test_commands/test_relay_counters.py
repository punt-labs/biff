"""Tests for how ``biff status`` reports a relay's counters."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

from biff.daemon.operations._relay_counters import relay_counters_json

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay


class _CountingRelay:
    @property
    def total_attempts(self) -> int:
        return 7

    @property
    def total_timeouts(self) -> int:
        return 2


class _SilentRelay:
    """A relay that keeps no counters, as the local relay does."""


def test_a_counting_relay_reports_attempts_and_timeouts() -> None:
    relay = cast("Relay", _CountingRelay())
    assert relay_counters_json(relay) == {"attempts": 7, "timeouts": 2}


def test_a_relay_without_counters_reports_none() -> None:
    assert relay_counters_json(cast("Relay", _SilentRelay())) is None
