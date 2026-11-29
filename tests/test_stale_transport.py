"""A stale transport setting is logged once per process, whatever else changes."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from biff.stale_transport import StaleTransport

if TYPE_CHECKING:
    import pytest


def test_the_variable_is_logged_once_across_checkouts_that_differ(
    caplog: pytest.LogCaptureFixture,
) -> None:
    StaleTransport._log.cache_clear()  # pyright: ignore[reportPrivateUsage]
    env = {"BIFF_MCP_TRANSPORT": "daemon"}

    with caplog.at_level(logging.INFO, logger="biff.stale_transport"):
        StaleTransport.from_settings({"mcp": {}}, env).log_once()
        StaleTransport.from_settings({}, env).log_once()

    lines = [
        r.getMessage() for r in caplog.records if "BIFF_MCP_TRANSPORT" in r.message
    ]
    assert lines == ["BIFF_MCP_TRANSPORT is gone; biff mcp always uses biffd (ignored)"]
