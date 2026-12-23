"""Use the daemon's isolated local relays for plugin lifecycle tests."""

from __future__ import annotations

import json
import secrets

import pytest

from tests.test_daemon.conftest import harness as daemon_harness, relay_seed

__all__ = ["daemon_harness", "relay_seed"]


@pytest.fixture
def account_key(monkeypatch: pytest.MonkeyPatch) -> str:
    key = secrets.token_hex(32)
    monkeypatch.setenv("BIFFD_ACCOUNT_KEYS", json.dumps({"devin": key}))
    return key
