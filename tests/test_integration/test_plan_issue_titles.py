"""The ``plan`` tool stores what the agent wrote and never looks an issue up."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.client.markers import read_plan_marker
from biff.wire.git_repo import get_repo_common_root

if TYPE_CHECKING:
    from pathlib import Path

    from tests._daemon_rig import DaemonCaller

# Bare ids biff used to expand (they match the old bead pattern
# ``^[a-z]+-[a-z0-9]{2,4}$``), so these fail if any lookup comes back.
EXPANDED_IDS = ("biff-ka4", "quarry-r9f", "biff-x1")
# Ids of the four trackers that pattern never matched: guards that every
# tracker's id is stored as written, not proof that a lookup is gone.
OTHER_IDS = ("bd-a3f8.1", "biff-a1b2c", "PL-2211", "#64")
BARE_IDS = EXPANDED_IDS + OTHER_IDS

# What the tool's description must tell the agent so that it writes "ID: title".
GUIDANCE = (
    "beads",
    "Linear",
    "Jira",
    "GitHub Issues",
    "ID: title",
    "PL-2211: remove the Lux beads hint",
    "bd show",
    "get_issue",
    "getJiraIssue",
    "gh issue view",
)


async def _stored(kai: DaemonCaller, message: str) -> tuple[str, str | None]:
    """Set *message* as kai's plan; return the reply and the plan-gate marker.

    The marker is ``None`` when none was written.
    """
    reply = await kai.call("plan", message=message)
    return reply, read_plan_marker(get_repo_common_root(), kai.session_id)


@pytest.mark.parametrize("message", BARE_IDS)
async def test_a_bare_issue_id_is_stored_as_written(
    kai: DaemonCaller, bd_sentinel: Path, message: str
) -> None:
    assert await _stored(kai, message) == (f"Plan:\n   {message}", message)
    assert not bd_sentinel.exists()


async def test_an_id_with_its_title_is_stored_verbatim(
    kai: DaemonCaller, bd_sentinel: Path
) -> None:
    message = "PL-2211: remove the Lux beads hint"

    assert await _stored(kai, message) == (f"Plan:\n   {message}", message)
    assert not bd_sentinel.exists()


@pytest.mark.parametrize("needle", GUIDANCE)
async def test_the_plan_description_tells_the_agent_to_write_id_and_title(
    kai: DaemonCaller, needle: str
) -> None:
    tools = {tool.name: tool for tool in await kai.server.list_tools()}

    assert needle in (tools["plan"].description or "")
