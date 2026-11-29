"""The shared daemon rig gives tests a ``kai``/``eric`` pair backed by a real biffd."""

from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING

import pytest

from biff.client.connection import ConnectionLostError
from biff.models import BiffConfig
from biff.session_routing import SessionRouting
from biff.testing import RecordingClient
from biff.testing.caller import StampedClient, caller_for
from tests._daemon_rig import (
    REPO,
    DaemonCaller,
    DaemonRig,
    biff_client,
    config,
    eric,
    eric_client,
    eric_state,
    kai,
    kai_client,
    kai_state,
    local_relay,
    recorder,
    rig,
    running,
    save_if_marked,
    save_transcript,
    shared_data_dir,
    state,
    transcript,
)

if TYPE_CHECKING:
    from pathlib import Path

    from biff.server.state import ServerState
    from biff.testing import Transcript

__all__ = [
    "biff_client",
    "config",
    "eric",
    "eric_client",
    "eric_state",
    "kai",
    "kai_client",
    "kai_state",
    "recorder",
    "rig",
    "shared_data_dir",
    "state",
    "transcript",
]


async def test_a_plan_set_by_kai_is_what_eric_fingers(
    rig: DaemonRig, kai: DaemonCaller, eric: DaemonCaller
) -> None:
    await kai.call("plan", message="writing the rig")

    text = await eric.call("finger", user="kai")

    # The words are the relay's; the requests prove biffd carried them.
    assert ("writing the rig" in text, {"plan", "finger"} <= set(rig.asked)) == (
        True,
        True,
    )


async def test_the_reads_of_both_users_are_asked_of_biffd(
    rig: DaemonRig, kai: DaemonCaller, eric: DaemonCaller
) -> None:
    await kai.call("plan", message="x")
    await eric.call("finger", user="kai")

    assert rig.asked == ["plan", "finger"]


async def test_a_call_names_the_session_the_caller_names(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    await kai.call("who", _caller=caller_for("named-session"))

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert held == {"named-session"}


async def test_a_call_with_no_caller_gets_the_stamped_clients_session(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    """``_caller=None`` is filled in by the stamped client, as in-process."""
    await kai.call("who", _caller=None)

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert held == {"kai-session"}


async def test_the_bare_and_recording_clients_act_as_the_same_session(
    rig: DaemonRig, kai: DaemonCaller, recorder: RecordingClient
) -> None:
    await recorder.call("who")
    await kai.client.call_tool("who", {})

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert held == {"kai-session"}


async def test_an_ordinary_call_names_the_users_own_session(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    await kai.call("who")

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert held == {"kai-session"}


async def test_the_bare_client_lists_what_a_recording_client_wraps(
    kai: DaemonCaller,
) -> None:
    tools = {t.name for t in await kai.client.list_tools()}

    assert ("who" in tools, kai.recording.client is kai.client) == (True, True)


async def test_the_state_is_bound_to_the_session_before_any_call(
    kai: DaemonCaller, state: ServerState
) -> None:
    want = SessionRouting("kai-session").session_key("kai")

    assert (state is kai.state, state.session_key) == (True, want)


async def test_a_client_may_be_given_another_session_id(rig: DaemonRig) -> None:
    client = await rig.client("kai", session_id="test-session")
    await client.call("who")

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert (client.state.session_key, held) == (
        SessionRouting("test-session").session_key("kai"),
        {"test-session"},
    )


async def test_biffd_names_each_users_sessions_from_tty1(
    kai: DaemonCaller, eric: DaemonCaller
) -> None:
    await kai.call("plan", message="a")
    await eric.call("plan", message="b")

    text = await kai.call("who")

    assert ("kai:tty1" in text, "eric:tty1" in text) == (True, True)


async def test_the_old_fixture_names_are_the_rigs(
    rig: DaemonRig,
    kai: DaemonCaller,
    eric: DaemonCaller,
    kai_state: ServerState,
    eric_state: ServerState,
    kai_client: StampedClient,
    eric_client: StampedClient,
    biff_client: StampedClient,
    recorder: RecordingClient,
    shared_data_dir: Path,
    config: BiffConfig,
) -> None:
    assert (
        kai_state is kai.state,
        eric_state is eric.state,
        kai_client is kai.client,
        eric_client is eric.client,
        biff_client is kai.client,
        recorder is kai.recording,
        shared_data_dir == rig.base,
        config == BiffConfig(user="kai", repo_name=REPO),
    ) == (True,) * 8


async def test_every_client_records_into_the_transcript_fixture(
    kai: DaemonCaller, eric: DaemonCaller, transcript: Transcript
) -> None:
    kai.transcript.title = "set through a client"
    await kai.call("plan", message="x")
    await eric.call("who")

    assert (transcript.title, [e.user for e in transcript.entries]) == (
        "set through a client",
        ["kai", "eric"],
    )


async def test_a_saved_transcript_is_named_for_its_test(
    kai: DaemonCaller, tmp_path: Path
) -> None:
    await kai.call("plan", message="hello there")

    path = save_transcript(kai.transcript, "test_it[a]", tmp_path / "out")

    assert (path.name, "hello there" in path.read_text()) == ("test_it_a.txt", True)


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

    assert (
        "from the first rig" in text,
        first.asked,
        second.asked,
    ) == (True, ["plan"], ["finger"])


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


async def test_the_same_user_in_two_rigs_on_one_relay_is_two_sessions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shared = tmp_path / "shared-relay"
    async with (
        running(tmp_path / "a", monkeypatch, local_relay, relay_dir=shared) as first,
        running(tmp_path / "b", monkeypatch, local_relay, relay_dir=shared) as second,
    ):
        here = await first.client("kai")
        there = await second.client("kai")
        await here.call("plan", message="here")
        await there.call("plan", message="there")

        text = await here.call("who")

    assert (here.state.session_key != there.state.session_key, text.count("kai:")) == (
        True,
        2,
    )


async def test_two_rigs_share_one_private_home_and_give_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = os.environ.get("HOME")
    async with running(tmp_path / "a", monkeypatch, local_relay):
        inside = os.environ["HOME"]
        async with running(tmp_path / "b", monkeypatch, local_relay):
            both = os.environ["HOME"]
        after_inner = os.environ["HOME"]

    assert (both, after_inner, os.environ.get("HOME")) == (inside, inside, before)
    assert inside != before


async def test_a_rig_leaves_no_task_behind_when_it_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.all_tasks()
    async with running(tmp_path, monkeypatch, local_relay) as env:
        kai = await env.client("kai")
        await kai.call("tty", name="kaitty")
        # An unconfirmed read starts the link's five-second settle timer.
        await kai.call("read_messages")
    await asyncio.sleep(0)

    assert asyncio.all_tasks() - started == set()


async def test_the_connections_a_rig_opened_are_closed_when_it_stops(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with running(tmp_path, monkeypatch, local_relay) as env:
        await (await env.client("kai")).call("who")
        opened = list(env.connected)

    with pytest.raises(ConnectionLostError):
        await opened[0].request("who")


class _Marked:
    def __init__(self, name: str, *, marked: bool) -> None:
        self.name = name
        self._marked = marked

    def get_closest_marker(self, name: str) -> object | None:
        return object() if self._marked and name == "transcript" else None


async def test_a_marked_test_saves_its_transcript_and_an_unmarked_one_does_not(
    kai: DaemonCaller, tmp_path: Path
) -> None:
    await kai.call("plan", message="x")

    out = tmp_path / "out"
    out.mkdir()

    saved = save_if_marked(kai.transcript, _Marked("a[1]", marked=True), out)
    unsaved = save_if_marked(kai.transcript, _Marked("b", marked=False), out)

    assert (saved, unsaved, sorted(p.name for p in out.iterdir())) == (
        out / "a_1.txt",
        None,
        ["a_1.txt"],
    )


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


async def test_a_config_given_to_a_client_is_the_one_its_state_has(
    rig: DaemonRig,
) -> None:
    given = BiffConfig(user="claude", kind="agent", repo_name="x", launched_by="jim")

    client = await rig.client("claude", config=given)

    assert client.state.config == given.model_copy(update={"repo_name": REPO})
