"""The shared daemon rig gives tests a ``kai``/``eric`` pair backed by a real biffd."""

from __future__ import annotations

import asyncio
import os
from typing import TYPE_CHECKING

import pytest
from fastmcp.exceptions import ToolError

from biff.client.caller_identity import CallerIdentity
from biff.client.connection import DaemonClient
from biff.daemon.stores.server import BiffDaemon
from biff.server.mcp_link import McpLink
from biff.testing import NotificationTracker, RecordingClient
from biff.testing.caller import StampedClient, caller_for
from biff.wire.models import BiffConfig
from biff.wire.session_routing import SessionRouting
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
    shared_data_dir,
    state,
    transcript,
)
from tests._state import session_key_of
from tests._transcripts import saved_transcripts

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
    "saved_transcripts",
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

    # each session's first call asks biffd for the name of its tty
    assert rig.asked == ["status", "plan", "status", "finger"]


async def test_a_call_names_the_session_the_caller_names(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    await kai.call("who", _caller=caller_for("named-session"))

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert held == {"named-session"}


async def test_a_call_with_no_caller_gets_the_stamped_clients_session(
    rig: DaemonRig, kai: DaemonCaller
) -> None:
    """``_caller=None`` is filled in by the stamped client."""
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

    assert (state is kai.state, session_key_of(state)) == (True, want)


async def test_a_client_may_be_given_another_session_id(rig: DaemonRig) -> None:
    client = await rig.client("kai", session_id="test-session")
    await client.call("who")

    held = {s.session_id for s in rig.daemon.status().sessions}

    assert (session_key_of(client.state), held) == (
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
    ) == (True, ["status", "plan"], ["status", "finger"])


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

    assert (first.asked, second.asked) == ([], ["status", "who"])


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

    assert (
        session_key_of(here.state) != session_key_of(there.state),
        text.count("kai:"),
    ) == (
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


@pytest.mark.transcript
@pytest.mark.usefixtures("saved_transcripts", "rig")
async def test_a_marked_test_has_its_transcript_saved_when_the_rig_stops(
    kai: DaemonCaller,
) -> None:
    kai.transcript.title = "saved by the fixture"
    await kai.call("plan", message="hello there")
    # saved_transcripts checks the file when this test's fixtures are torn down.


@pytest.mark.usefixtures("saved_transcripts", "rig")
async def test_an_unmarked_test_has_no_transcript_saved(kai: DaemonCaller) -> None:
    await kai.call("plan", message="hello there")


async def test_the_rig_closes_connections_before_it_stops_the_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_close = DaemonClient.close

    async def closing(self: DaemonClient) -> None:
        events.append("close")
        await real_close(self)

    real_stop = BiffDaemon.stop

    async def stopping(self: BiffDaemon) -> None:
        events.append("stop")
        await real_stop(self)

    monkeypatch.setattr(DaemonClient, "close", closing)
    monkeypatch.setattr(BiffDaemon, "stop", stopping)
    async with running(tmp_path, monkeypatch, local_relay) as env:
        await (await env.client("kai")).call("who")
        opened = len(env.connected)

    stopped = events.index("stop")
    assert opened >= 1
    assert (stopped >= opened, set(events[:stopped]), events[stopped:]) == (
        True,
        {"close"},
        ["stop"],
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
    client = await rig.client("kai", dormant=True)

    assert client.state.checkout.off is True


async def test_a_config_given_to_a_client_is_the_one_its_state_has(
    rig: DaemonRig,
) -> None:
    given = BiffConfig(user="claude", kind="agent", repo_name="x", launched_by="jim")

    client = await rig.client("claude", config=given)

    assert client.state.config == given


async def test_an_agent_config_is_seen_as_agent_by_another_clients_who(
    rig: DaemonRig, eric: DaemonCaller
) -> None:
    agent = await rig.client(
        "claude",
        config=BiffConfig(
            user="claude", kind="agent", repo_name=REPO, launched_by="jim"
        ),
    )
    # biffd registers the session on this request, before the client's own server
    # has made a call that could register it.
    await rig.link("claude").ask(agent.session_id, "who")

    seen = await eric.call("who")

    assert ("MGR" in seen, "jim" in seen) == (True, True)


async def test_a_config_keeps_the_repository_it_names(rig: DaemonRig) -> None:
    client = await rig.client(
        "claude", config=BiffConfig(user="claude", repo_name="_named")
    )
    seen = await client.call("who")

    assert (client.state.config.repo_name, "_named" in seen) == ("_named", True)


async def test_clients_whose_configs_name_one_repository_share_it(
    rig: DaemonRig,
) -> None:
    here = await rig.client("kai", config=BiffConfig(user="kai", repo_name="_named"))
    there = await rig.client("eric", config=BiffConfig(user="eric", repo_name="_named"))
    await here.call("plan", message="shared")

    assert "shared" in await there.call("finger", user="kai")


async def test_a_repo_and_a_config_that_disagree_are_refused(rig: DaemonRig) -> None:
    with pytest.raises(ValueError, match="_named"):
        await rig.client(
            "kai",
            repo=rig.repo("other"),
            config=BiffConfig(user="kai", repo_name="_named"),
        )


async def test_a_rig_that_fails_to_stop_still_stops_everything_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started = asyncio.all_tasks()
    async with running(tmp_path, monkeypatch, local_relay) as env:
        kai = await env.client("kai")
        await kai.call("tty", name="kaitty")
        await kai.call("read_messages")  # starts a five-second settle timer

        async def refuse() -> None:
            msg = "a server's lifespan failed on exit"
            raise RuntimeError(msg)

        env.stack.push_async_callback(refuse)
        with pytest.raises(RuntimeError, match="lifespan failed on exit"):
            await env.close()
        await asyncio.sleep(0)

        left = asyncio.all_tasks() - started - {asyncio.current_task()}

    assert left == set()


async def test_an_unbound_client_binds_on_its_first_call(rig: DaemonRig) -> None:
    client = await rig.client("kai", bound=False)
    before = client.state.bound_session_id is not None

    await client.call("who")

    assert (before, (client.state.bound_session_id is not None)) == (False, True)


async def test_a_client_whose_user_differs_from_its_configs_is_refused(
    rig: DaemonRig,
) -> None:
    with pytest.raises(ValueError, match="claude"):
        await rig.client("kai", config=BiffConfig(user="claude", repo_name=REPO))


async def test_a_link_that_fails_to_close_does_not_keep_the_next_from_closing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempted: list[McpLink] = []
    real_close = McpLink.close

    async def closing(self: McpLink, *, settle_reads: bool = False) -> None:
        attempted.append(self)
        if len(attempted) == 1:
            msg = "the first link refused"
            raise RuntimeError(msg)
        await real_close(self, settle_reads=settle_reads)

    monkeypatch.setattr(McpLink, "close", closing)
    async with running(tmp_path, monkeypatch, local_relay) as env:
        links = [env.link("kai"), env.link("eric")]
        with pytest.raises(RuntimeError, match="first link refused"):
            await env.close()
        tried = list(attempted)

    assert [any(link is t for t in tried) for link in links] == [True, True]


async def test_a_connection_that_fails_to_close_does_not_keep_the_next_from_closing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_close = DaemonClient.close
    attempted: list[DaemonClient] = []
    async with running(tmp_path, monkeypatch, local_relay) as env:
        await (await env.client("kai")).call("who")
        await (await env.client("eric")).call("who")
        env.links.clear()  # leave the closing of connections to the rig itself
        first = env.connected[0]

        async def closing(self: DaemonClient) -> None:
            attempted.append(self)
            if self is first:
                msg = "the first connection refused"
                raise RuntimeError(msg)
            await real_close(self)

        monkeypatch.setattr(DaemonClient, "close", closing)
        with pytest.raises(RuntimeError, match="first connection refused"):
            await env.close()
        tried = list(attempted)
        monkeypatch.setattr(DaemonClient, "close", real_close)

    assert [any(c is t for t in tried) for c in env.connected[:2]] == [True, True]


@pytest.mark.transcript
@pytest.mark.parametrize("flavour", ["a", "b"])
@pytest.mark.usefixtures("saved_transcripts", "rig")
async def test_a_parametrized_marked_test_saves_under_its_underscored_name(
    kai: DaemonCaller, flavour: str
) -> None:
    await kai.call("plan", message=flavour)


async def test_a_tracked_client_is_a_legacy_client_whose_notifications_are_counted(
    rig: DaemonRig,
) -> None:
    tracker = NotificationTracker()
    kai = await rig.client("kai", tracker=tracker)
    eric = await rig.client("eric")
    await kai.call("who")
    before = tracker.tool_list_changed_count

    await eric.call("write", to="kai", message="hello")
    await kai.call("who")  # the call is what shows what has arrived

    assert (kai.client.mode, tracker.tool_list_changed_count > before) == (
        "legacy",
        True,
    )


async def test_a_client_with_no_tracker_is_not_a_legacy_client(rig: DaemonRig) -> None:
    kai = await rig.client("kai")

    assert kai.client.mode == "auto"


async def test_a_default_caller_is_who_an_unstamped_call_acts_as(
    rig: DaemonRig,
) -> None:
    devin = await rig.client(
        "devin",
        default_caller=CallerIdentity("fixed-startup", "devin"),
        stamped=False,
        bound=False,
    )

    text = (await devin.client.call_tool("who", {})).data

    assert (
        "devin" in text,
        devin.state.bound_session_id,
        any(s.session_id == "fixed-startup" for s in rig.daemon.status().sessions),
    ) == (True, "fixed-startup", True)


async def test_an_unstamped_call_with_no_default_caller_is_refused(
    rig: DaemonRig,
) -> None:
    devin = await rig.client("devin", stamped=False, bound=False)

    with pytest.raises(ToolError, match="stamping hook"):
        await devin.client.call_tool("who", {})


async def test_an_unstamped_client_calls_as_the_launch_identity_not_its_session(
    rig: DaemonRig,
) -> None:
    devin = await rig.client(
        "devin",
        default_caller=CallerIdentity("fixed-startup", "devin"),
        stamped=False,
        bound=False,
    )

    await devin.call("who")

    assert devin.state.bound_session_id == "fixed-startup"


async def test_an_unstamped_call_with_no_default_caller_is_refused_through_call(
    rig: DaemonRig,
) -> None:
    devin = await rig.client("devin", stamped=False, bound=False)

    with pytest.raises(ToolError, match="stamping hook"):
        await devin.call("who")
