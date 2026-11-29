"""A test file that overrides ``config`` gets clients built from it, not defaults."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.models import BiffConfig
from tests._daemon_rig import (
    DaemonCaller,
    DaemonRig,
    eric,
    kai,
    rig,
    state,
)

if TYPE_CHECKING:
    from biff.server.state import ServerState

__all__ = ["eric", "kai", "rig", "state"]


@pytest.fixture
def config() -> BiffConfig:
    return BiffConfig(
        user="claude", kind="agent", repo_name="_test-override", launched_by="jim"
    )


async def test_kai_is_the_user_the_config_names(kai: DaemonCaller) -> None:
    assert (kai.user, kai.state.config.kind, kai.state.config.launched_by) == (
        "claude",
        "agent",
        "jim",
    )


async def test_both_users_are_in_the_repository_the_config_names(
    kai: DaemonCaller, eric: DaemonCaller
) -> None:
    assert (kai.state.config.repo_name, eric.state.config.repo_name) == (
        "_test-override",
        "_test-override",
    )


async def test_the_state_fixture_carries_the_config(state: ServerState) -> None:
    assert state.config.repo_name == "_test-override"


async def test_the_other_user_sees_the_agent_row_the_config_describes(
    rig: DaemonRig, kai: DaemonCaller, eric: DaemonCaller
) -> None:
    here = rig.repo(kai.state.config.repo_name)
    await rig.link(kai.user, repo=here).ask(kai.session_id, "who")

    seen = await eric.call("who")

    assert ("claude:" in seen, "_test-override" in seen, "jim" in seen) == (
        True,
        True,
        True,
    )
