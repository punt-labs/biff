"""Tests for the FastMCP application factory."""

from __future__ import annotations

from fastmcp import FastMCP

from biff.server.server_factory import ServerFactory
from biff.server.state import ServerState


class TestCreateServer:
    def test_returns_fastmcp_instance(self, state: ServerState) -> None:
        mcp = ServerFactory.create_server(state)
        assert isinstance(mcp, FastMCP)

    def test_server_name(self, state: ServerState) -> None:
        mcp = ServerFactory.create_server(state)
        assert mcp.name == "biff"

    async def test_registers_only_the_checkout_tools(self, state: ServerState) -> None:
        # biffd answers every messaging tool; McpAssembly.answer_from adds them.
        mcp = ServerFactory.create_server(state)
        tool_names = {t.name for t in await mcp.list_tools()}
        assert tool_names == {"biff", "status", "biff_relay", "set_poll_interval"}

    async def test_no_duplicate_tools(self, state: ServerState) -> None:
        mcp = ServerFactory.create_server(state)
        tools = await mcp.list_tools()
        names = [t.name for t in tools]
        assert len(names) == len(set(names))
