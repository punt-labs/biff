"""Shared fixtures for server tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.server.state import ServerState
from biff.wire.models import BiffConfig
from tests._state import create_state
from tests._unused import unused

_TEST_REPO = "_test-server"


@pytest.fixture
def config() -> BiffConfig:
    return BiffConfig(user="kai", repo_name=_TEST_REPO)


@pytest.fixture
def state(tmp_path: Path, config: BiffConfig) -> ServerState:
    unused(tmp_path)
    return create_state(config, tty="tty1")
