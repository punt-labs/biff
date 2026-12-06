"""Fixtures for MCP protocol integration tests: the shared daemon rig."""

from __future__ import annotations

from fastmcp.client.client import CallToolResult

from tests._daemon_rig import (
    biff_client,
    config,
    eric,
    eric_client,
    eric_state,
    kai,
    kai_client,
    kai_state,
    recorder,
    relay,
    rig,
    shared_data_dir,
    state,
    transcript,
)

__all__ = [
    "CallToolResult",
    "biff_client",
    "config",
    "eric",
    "eric_client",
    "eric_state",
    "kai",
    "kai_client",
    "kai_state",
    "recorder",
    "relay",
    "rig",
    "shared_data_dir",
    "state",
    "transcript",
]
