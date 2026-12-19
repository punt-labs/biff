"""Proof-of-concept: Claude Agent SDK drives biff via MCP.

Validates that the SDK can:
1. Launch a Claude session with biff as an MCP server
2. Claude discovers and calls biff tools
3. Tool results flow back through the session
4. Cross-user visibility works across two SDK sessions sharing one biffd
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import StdioTransport

from biff.testing.caller import StampedClient, caller_for
from tests._stdio import STDIO_SCRIPT

if TYPE_CHECKING:
    from pathlib import Path

    from tests._biffd_process import Biffd

    from ._client import SDKClient

pytestmark = pytest.mark.sdk


class TestSDKCanCallBiffTools:
    """Verify the SDK can drive a Claude session that calls biff tools."""

    async def test_plan_tool_via_sdk(self, kai: SDKClient) -> None:
        """Claude sets a plan via the biff MCP server."""
        result = await kai.prompt(
            'Call the "plan" tool with message "testing SDK integration".'
        )

        assert result.tool_calls, "Expected at least one tool call"
        plans = [tc for tc in result.tool_calls if tc.name == "plan"]
        names = [tc.name for tc in result.tool_calls]
        assert plans, f"Expected plan call, got: {names}"
        assert plans[0].arguments.get("message") == "testing SDK integration"
        assert not result.is_error

    @pytest.mark.usefixtures("kai")
    async def test_finger_tool_via_sdk(
        self, eric: SDKClient, biffd: Biffd, repo: Path
    ) -> None:
        """Claude checks a user's status via the finger tool."""
        # Set kai's plan via direct subprocess (no API call)

        transport = StdioTransport(
            command=sys.executable,
            args=[STDIO_SCRIPT, "--user", "kai"],
            env={"HOME": str(biffd.home), "PUNT_TELEMETRY": "off"},
            cwd=str(repo),
        )
        async with StampedClient.declaring(
            caller_for("kai-session"), transport
        ) as client:
            await client.call_tool("plan", {"message": "working on SDK spike"})

            # SDK session: eric fingers kai while kai's server is live
            result = await eric.prompt('Call the "finger" tool with user "@kai".')

        fingers = [tc for tc in result.tool_calls if tc.name == "finger"]
        names = [tc.name for tc in result.tool_calls]
        assert fingers, f"Expected finger call, got: {names}"
        assert "working on SDK spike" in result.tool_output


class TestCrossSessionVisibility:
    """Two SDK-driven sessions share state through biffd."""

    @pytest.mark.transcript
    async def test_plan_visible_across_sessions(
        self, kai: SDKClient, eric: SDKClient
    ) -> None:
        """kai sets plan in one session; eric sees it in another."""
        kai.transcript.title = "SDK: cross-session plan visibility"
        kai.transcript.description = (
            "Two Claude Code sessions share presence state via filesystem."
        )

        async with kai.live_prompt(
            'Call the "plan" tool with message "cross-session test".'
        ):
            who = await eric.prompt('Call the "who" tool to see who is online.')
            finger = await eric.prompt('Call the "finger" tool with user "@kai".')

        assert "kai:" in who.tool_output
        assert "cross-session test" in finger.tool_output
