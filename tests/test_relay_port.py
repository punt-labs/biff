"""Tests for ``biff.relay_port``."""

from __future__ import annotations

import pytest

from biff.nats_relay import NatsRelay
from biff.relay import LocalRelay
from biff.relay_port import (
    SESSION_TTL_SECONDS,
    Relay,
    RelayLifecycle,
    RelayMail,
    RelayPresence,
    RelaySessionHistory,
    RelayTtyNames,
    RelayWall,
)

_CONCERNS = (
    RelayMail,
    RelayPresence,
    RelaySessionHistory,
    RelayWall,
    RelayTtyNames,
    RelayLifecycle,
)


def _methods(protocol: type) -> set[str]:
    return {
        name
        for name, value in vars(protocol).items()
        if callable(value) and not name.startswith("_")
    }


class TestRelayProtocol:
    @pytest.mark.parametrize("concern", _CONCERNS)
    def test_relay_inherits_every_concern(self, concern: type) -> None:
        assert concern in Relay.mro()

    @pytest.mark.parametrize("concern", _CONCERNS)
    @pytest.mark.parametrize("implementation", [LocalRelay, NatsRelay])
    def test_implementations_define_every_concern_method(
        self, implementation: type, concern: type
    ) -> None:
        missing = {
            name for name in _methods(concern) if not hasattr(implementation, name)
        }
        assert missing == set()

    def test_session_ttl_covers_a_weekend(self) -> None:
        assert SESSION_TTL_SECONDS == 3 * 24 * 60 * 60
