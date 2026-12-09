"""The daemon's log says how long each hello and each request took."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.daemon import connection

if TYPE_CHECKING:
    import pytest

    from tests.test_daemon.conftest import Harness


async def test_a_hello_logs_how_long_it_took(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger=connection.logger.name):
        await harness.connect("s-kai", "kai", cwd="/work/org-repo")

    messages = [r.getMessage() for r in caplog.records]
    assert any(
        m.startswith("hello for session s-kai took ") and "client=" in m
        for m in messages
    ), messages


async def test_a_slow_request_logs_its_method_and_duration(
    harness: Harness,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kai = await harness.connect("s-kai", "kai", cwd="/work/org-repo")
    monkeypatch.setattr(connection, "SLOW_REQUEST_SECONDS", 0.0)

    with caplog.at_level(logging.INFO, logger=connection.logger.name):
        await kai.request("who")

    messages = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("who took ") for m in messages), messages


async def test_a_fast_request_does_not_log_at_info(
    harness: Harness,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kai = await harness.connect("s-kai", "kai", cwd="/work/org-repo")
    monkeypatch.setattr(connection, "SLOW_REQUEST_SECONDS", 3600.0)

    with caplog.at_level(logging.INFO, logger=connection.logger.name):
        await kai.request("who")

    assert not [r for r in caplog.records if r.getMessage().startswith("who took ")]
