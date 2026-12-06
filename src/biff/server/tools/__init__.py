"""The tools this process answers itself: each edits files in the checkout.

biffd answers every other tool (``biff.server.daemon_*``).  These four change
only this checkout's configuration, as ``biff enable`` and ``biff relay`` do
from the command line.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from biff.server.tools import biff_relay, biff_toggle, poll_config

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from biff.server.state import ServerState

__all__ = ["register_all_tools"]


def register_all_tools(mcp: FastMCP[ServerState], state: ServerState) -> None:
    """Register the checkout-configuration tools on the server."""
    biff_relay.register(mcp, state)
    biff_toggle.register(mcp, state)
    poll_config.register(mcp, state)
