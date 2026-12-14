"""The options the root CLI context hands to the MCP server entry."""

from __future__ import annotations

import dataclasses

from biff.mcp_invocation import McpInvocation


def test_invocation_is_a_value_of_user_usage_toggle_and_display() -> None:
    assert [f.name for f in dataclasses.fields(McpInvocation)] == [
        "user",
        "usage",
        "toggle",
        "display",
    ]
