"""The tools this process answers itself: each edits files in the checkout.

biffd answers every other tool (``biff.mcp.daemon_*``).  These four change
only this checkout's configuration, as ``biff enable`` and ``biff relay`` do
from the command line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.mcp.tools import biff_relay, biff_toggle, poll_config

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from biff.mcp.state import ServerState

__all__ = ["register_all_tools"]


def register_all_tools(mcp: FastMCP[ServerState], state: ServerState) -> None:
    """Register the checkout-configuration tools on the server."""
    biff_relay.RelayTool(state.config_files, state.checkout.repo_root).register(mcp)
    biff_toggle.register(mcp, state)
    poll_config.PollTool(state.config_files, state.checkout.repo_root).register(
        mcp, state
    )
