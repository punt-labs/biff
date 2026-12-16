"""Tests for ``biff.daemon.domain.channel_check_port``."""

from __future__ import annotations

from biff.daemon.domain.channel_check_port import (
    CheckConfirmation,
    CheckLostError,
    CheckRefusedError,
)
from biff.daemon.stores.channel_check_pending import PendingCheck


def _methods(protocol: type) -> set[str]:
    return {
        name
        for name, value in vars(protocol).items()
        if callable(value) and not name.startswith("_")
    }


class TestCheckConfirmation:
    def test_the_pending_check_defines_everything_the_protocol_asks_for(self) -> None:
        assert _methods(CheckConfirmation) == {"confirmed", "close"}
        assert _methods(CheckConfirmation) - set(dir(PendingCheck)) == set()


class TestCheckErrors:
    def test_a_refusal_carries_the_reason(self) -> None:
        assert str(CheckRefusedError("rate-limited")) == "rate-limited"

    def test_a_lost_wait_is_a_connection_error(self) -> None:
        assert issubclass(CheckLostError, ConnectionError)

    def test_a_refusal_is_not_a_lost_wait(self) -> None:
        assert not issubclass(CheckRefusedError, CheckLostError)
        assert not issubclass(CheckLostError, CheckRefusedError)
