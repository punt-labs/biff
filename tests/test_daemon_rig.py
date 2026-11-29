"""The shared daemon rig gives tests a ``kai``/``eric`` pair backed by a real biffd."""

from __future__ import annotations

from typing import TYPE_CHECKING

from tests._daemon_rig import (
    DaemonCaller,
    DaemonRig,
    eric,
    kai,
    local_relay,
    rig,
    running,
    state,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from biff.server.state import ServerState

__all__ = ["eric", "kai", "rig", "state"]


async def test_a_plan_set_by_kai_is_what_eric_fingers(
    kai: DaemonCaller, eric: DaemonCaller
) -> None:
    await kai.call("plan", message="writing the rig")

    text = await eric.call("finger", user="kai")

    assert "writing the rig" in text


async def test_the_reads_of_both_users_are_asked_of_biffd(
    rig: DaemonRig, kai: DaemonCaller, eric: DaemonCaller
) -> None:
    await kai.call("plan", message="x")
    await eric.call("finger", user="kai")

    assert "finger" in rig.asked


async def test_the_state_fixture_is_the_state_behind_kai(
    kai: DaemonCaller, state: ServerState
) -> None:
    assert state is kai.state


async def test_a_call_may_name_another_caller_or_none(kai: DaemonCaller) -> None:
    other = await kai.call("who", _caller={"session_id": "other", "agent_id": "4242"})

    assert "kai" in other


async def test_two_rigs_on_one_repository_see_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared-relay"
    async with (
        running(tmp_path / "a", monkeypatch, local_relay, relay_dir=shared) as first,
        running(tmp_path / "b", monkeypatch, local_relay, relay_dir=shared) as second,
    ):
        kai = await first.client("kai")
        eric = await second.client("eric")
        await kai.call("plan", message="from the first rig")

        text = await eric.call("finger", user="kai")

    assert "from the first rig" in text


async def test_each_rig_counts_only_what_its_own_clients_ask(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared-relay"
    async with (
        running(tmp_path / "a", monkeypatch, local_relay, relay_dir=shared) as first,
        running(tmp_path / "b", monkeypatch, local_relay, relay_dir=shared) as second,
    ):
        eric = await second.client("eric")
        await eric.call("who")

    assert (first.asked, second.asked) == ([], ["who"])


async def test_a_second_repository_has_a_relay_of_its_own(rig: DaemonRig) -> None:
    other = rig.repo("other-repo")
    here = await rig.client("kai")
    there = await rig.client("eric", repo=other)
    await here.call("plan", message="in the first repository")

    text = await there.call("who")

    assert ("other-repo" in text, "kai" in text) == (True, False)


async def test_a_repository_asked_for_twice_is_the_same_repository(
    rig: DaemonRig,
) -> None:
    assert rig.repo("other-repo") is rig.repo("other-repo")


async def test_state_fields_reach_the_server_behind_the_client(rig: DaemonRig) -> None:
    client = await rig.client("kai", hostname="another-host", dormant=True)

    assert (client.state.hostname, client.state.dormant) == ("another-host", True)
