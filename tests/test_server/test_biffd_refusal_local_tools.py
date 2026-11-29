"""A biffd that refuses this process still lets the person change biff's settings."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.models import BiffConfig
from biff.testing.caller import caller_for
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["rig"]

_REFUSED = "relay settings must equal biffd's"


@pytest.fixture
async def kai(rig: DaemonRig, tmp_path: Path) -> DaemonCaller:
    """A client whose biffd refuses to name this process's session."""
    kai = await rig.client(
        "kai",
        config=BiffConfig(user="kai", repo_name="_test-refused"),
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
        bound=False,
    )

    async def refused() -> str:
        raise ToolError(_REFUSED)

    object.__setattr__(kai.state, "biffd_tty_name", refused)
    return kai


async def _call(kai: DaemonCaller, tool: str, arguments: dict[str, object]) -> str:
    result = await kai.client.call_tool(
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
    kai: DaemonCaller, tool: str, arguments: dict[str, object]
) -> None:
    said = await _call(kai, tool, arguments)

    assert _REFUSED not in said


@pytest.mark.parametrize("tool", ["who", "read_messages"])
async def test_the_tools_that_need_biffd_still_report_the_refusal(
    kai: DaemonCaller, tool: str
) -> None:
    with pytest.raises((ToolError, MCPError), match="relay settings"):
        await _call(kai, tool, {})
