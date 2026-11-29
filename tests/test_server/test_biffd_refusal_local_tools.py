"""A biffd that refuses this process still lets the person change biff's settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from biff.server.state import ServerState

_REFUSED = "relay settings must equal biffd's"


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    state = create_state(
        BiffConfig(user="kai", repo_name="_test-refused"),
        tmp_path / "data",
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
    )

    async def refused() -> str:
        raise ToolError(_REFUSED)

    object.__setattr__(state, "biffd_tty_name", refused)
    return state


async def _call(state: ServerState, tool: str, arguments: dict[str, object]) -> str:
    async with StampedClient(FastMCPTransport(create_server(state))) as client:
        result = await client.call_tool(
            tool, {**arguments, "_caller": caller_for("s-1")}
        )
    return str(result.content)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("biff", {"action": "disable"}),
        ("biff_relay", {"relay_type": "local"}),
    ],
    ids=["activation", "relay-configuration"],
)
async def test_the_settings_tools_run_while_biffd_refuses(
    state: ServerState, tool: str, arguments: dict[str, object]
) -> None:
    said = await _call(state, tool, arguments)

    assert _REFUSED not in said


@pytest.mark.parametrize("tool", ["who", "read_messages"])
async def test_the_tools_that_need_biffd_still_report_the_refusal(
    state: ServerState, tool: str
) -> None:
    with pytest.raises((ToolError, MCPError), match="relay settings"):
        await _call(state, tool, {})
