"""A marker biff cannot read at startup is logged as that, not as biffd failing."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from functools import partial
from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.server.server_factory import ServerFactory
from biff.testing.caller import StampedClient
from biff.wire._stdlib import is_enabled
from biff.wire.models import BiffConfig
from tests._state import create_state


@pytest.fixture
def unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-1")
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    directory.chmod(0)
    yield tmp_path
    directory.chmod(0o700)


async def test_startup_names_the_marker_and_does_not_blame_biffd(
    unreadable: Path, caplog: pytest.LogCaptureFixture
) -> None:
    state = create_state(
        BiffConfig(user="kai", repo_name="_test-startup"),
        markers=partial(is_enabled, unreadable),
        repo_root=unreadable,
    )

    with caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"):
        async with StampedClient(FastMCPTransport(ServerFactory.create_server(state))):
            pass

    assert (
        str(unreadable / ".punt-labs" / "biff") in caplog.text,
        "biffd" in caplog.text,
    ) == (True, False)
