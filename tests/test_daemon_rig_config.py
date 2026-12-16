"""A test file that overrides ``config`` gets clients built from it, not defaults."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from biff.relay import LocalRelay
from biff.wire.models import BiffConfig, UserSession
from tests._daemon_rig import (
    DaemonCaller,
    DaemonRig,
    eric,
    kai,
    rig,
    shared_data_dir,
    state,
)

if TYPE_CHECKING:
    from pathlib import Path

    from biff.server.state import ServerState

__all__ = ["eric", "kai", "rig", "shared_data_dir", "state"]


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


@pytest.mark.usefixtures("kai")
async def test_rig_base_is_the_relay_of_the_repository_the_config_names(
    rig: DaemonRig, eric: DaemonCaller
) -> None:
    """The seeded user must be seen first: an absent-user check proves nothing."""
    await LocalRelay(rig.base).update_session(
        UserSession(user="priya", tty="tty9", repo="_test-override", plan="seeded")
    )

    seen = await eric.call("who")

    assert "priya" in seen


async def test_the_shared_data_dir_fixture_is_that_relay_too(
    rig: DaemonRig, shared_data_dir: Path
) -> None:
    assert shared_data_dir == rig.base == rig.repo("_test-override").data_dir
