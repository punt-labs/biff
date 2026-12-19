"""Channel events reach a live interactive Claude Code session.

Channels are stdio-only and interactive-only: the Agent SDK and raw stdio never
receive them, so this drives a real ``claude`` in tmux and reads its screen.  A
second biff user writes to it through the CLI; the event must show in the pane
and ``biff.log`` must record it.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator

import pytest

from tests.test_claude_channels.launches import LAUNCHES, select_launches
from tests.test_claude_channels.rig import SENDER, ChannelRig, Launch, channel_rig

pytestmark = pytest.mark.claude_channels


def _requested_launches() -> list[object]:
    """Return the launches to run, never raising: collection must not abort.

    A blank or unknown ``BIFF_CHANNEL_LAUNCHES`` becomes one case that fails when
    the tier runs, so the default suite, which deselects this tier, still collects.
    """
    try:
        names = select_launches(os.environ.get("BIFF_CHANNEL_LAUNCHES"))
    except ValueError as exc:
        return [pytest.param(str(exc), id="invalid-selection")]
    return list(names)


@pytest.fixture
def private_nats() -> Iterator[str]:
    with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(  # noqa: S603
            [  # noqa: S607
                "nats-server",
                "-a",
                "127.0.0.1",
                "-p",
                "-1",
                "-js",
                "-sd",
                directory,
            ],
            cwd=directory,
            env={"HOME": directory, "PATH": os.environ["PATH"]},
            stderr=log,
        )
        try:
            for _ in range(100):
                text = os.pread(log.fileno(), 65536, 0).decode()
                match = re.search(
                    r"Listening for client connections on 127.0.0.1:(\d+)", text
                )
                if match and "Server is ready" in text:
                    yield f"nats://127.0.0.1:{match[1]}"
                    return
                time.sleep(0.05)
            pytest.fail("NATS startup failed")
        finally:
            proc.terminate()
            proc.wait(timeout=10)


@pytest.fixture(scope="module", params=_requested_launches())
def launch(request: pytest.FixtureRequest) -> Launch:
    if request.param not in LAUNCHES:
        pytest.fail(str(request.param), pytrace=False)
    for tool in ("tmux", "claude", "mcp-proxy", "nats-server"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is not on PATH")
    return LAUNCHES[request.param]


@pytest.fixture
def rig(launch: Launch, private_nats: str) -> Iterator[ChannelRig]:
    """An unacknowledged notice in one test must not block the next test."""
    with channel_rig(launch, private_nats) as rig:
        rig.start_receiver()
        yield rig


@pytest.mark.parametrize("declare_pid", [False, True], ids=["native", "declared-pid"])
def test_two_sessions(
    launch: Launch,
    private_nats: str,
    *,
    declare_pid: bool,
) -> None:
    with channel_rig(launch, private_nats) as pair:
        expected: dict[str, str] = {}
        for name in ("first", "second"):
            pair.start_receiver(name, declare_pid=declare_pid)
            active = pair.connections()
            (session,) = active.keys() - expected.keys()
            expected[session] = pair.pane_pid()
        logging.getLogger(__name__).info("X-Biff-Session to X-Biff-Run: %s", active)
        assert active.keys() == expected.keys()
        assert len(active) == 2
        assert pair.log_text().count("client=claude-code/") >= 2
        # Only a hook declares the run. The MCP process can inherit the
        # outer Claude's PID, which must never replace this session's run.
        assert all(run is None for run in active.values())


def _logged(rig: ChannelRig, kind: str) -> bool:
    """Whether biff.log records the event: queued for the client, not displayed."""
    return re.search(rf"channel event \({kind}\) queued", rig.log_text()) is not None


class TestChannelDelivery:
    """Each kind of arrival shows up in the receiving session's pane.

    The log line says an event was queued for the client; only the pane shows it
    displayed.
    """

    def test_mail_event_shows_in_the_pane(self, rig: ChannelRig) -> None:
        rig.send_mail("channel mail probe")

        pane = rig.wait_for_pane(r"Call read_messages: new biff mail")
        assert "channel mail probe" not in pane
        assert "call read_messages now" not in pane, "the nudge hook was not silenced"
        assert _logged(rig, "mail"), rig.log_text()

    def test_wall_event_shows_in_the_pane(self, rig: ChannelRig) -> None:
        rig.post_wall("channel wall probe")

        pane = rig.wait_for_pane(r"Call wall: new wall")
        assert f"new wall from {SENDER}" not in pane
        assert "channel wall probe" not in pane
        assert _logged(rig, "wall"), rig.log_text()

    def test_talk_invite_event_shows_in_the_pane(self, rig: ChannelRig) -> None:
        rig.invite_to_talk("channel talk probe")

        pane = rig.wait_for_pane(r"Call talk_read: talk invite")
        assert f"invite from {SENDER}" not in pane and "channel talk probe" not in pane
        assert _logged(rig, "talk_invite"), rig.log_text()
