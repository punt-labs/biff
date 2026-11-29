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
        StaleTransport.from_settings({"mcp": {"transport": "x"}}, env).log_once()
        StaleTransport.from_settings({}, env).log_once()

    lines = [
        r.getMessage() for r in caplog.records if "BIFF_MCP_TRANSPORT" in r.message
    ]
    assert lines == ["BIFF_MCP_TRANSPORT is gone; biff mcp always uses biffd (ignored)"]


def test_a_log_filtered_to_warning_still_shows_it(
    caplog: pytest.LogCaptureFixture,
) -> None:
    StaleTransport._log.cache_clear()  # pyright: ignore[reportPrivateUsage]

    with caplog.at_level(logging.WARNING, logger="biff.stale_transport"):
        StaleTransport.from_settings({"mcp": {"transport": "x"}}, {}).log_once()

    assert "mcp.transport is gone" in caplog.text


def test_only_the_transport_key_makes_the_mcp_section_stale() -> None:
    assert not StaleTransport.from_settings({"mcp": {}}, {}).found
    assert not StaleTransport.from_settings({"mcp": {"other": 1}}, {}).found
    assert StaleTransport.from_settings({"mcp": {"transport": "x"}}, {}).found
