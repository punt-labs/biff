"""The options the root CLI context hands to the MCP server entry."""

from __future__ import annotations

import dataclasses

from biff.client.mcp_invocation import McpInvocation


def test_invocation_is_a_value_of_user_usage_toggle_config_files_and_display() -> None:
    assert [f.name for f in dataclasses.fields(McpInvocation)] == [
        "user",
        "usage",
        "toggle",
        "config_files",
        "display",
    ]
