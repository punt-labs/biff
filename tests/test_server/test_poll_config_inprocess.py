"""``get_poll_status`` of the in-process server counts NatsRelay's real requests.

The rig's counter tests (test_poll_config.py) prove biffd forwards the counters of
the relay it holds; these drive ``NatsRelay``'s own health counters, which the
daemon path cannot, because the daemon needs a relay that dials.  They go with the
in-process tool.
"""

from __future__ import annotations

from pathlib import Path

from fastmcp.tools.function_tool import FunctionTool

from biff.models import BiffConfig
from biff.nats_relay import NatsRelay
from biff.server.app import create_server
from biff.server.state import ServerState
from tests._state import create_state

_TEST_REPO = "_test-server"


def _make_state(tmp_path: Path, *, poll_interval: float = 2.0) -> ServerState:
    config = BiffConfig(user="kai", repo_name=_TEST_REPO, poll_interval=poll_interval)
    return create_state(
        config,
        tmp_path,
        tty="tty1",
        hostname="test-host",
        pwd="/test",
        repo_root=tmp_path,
    )


async def _get_tool_fn(state: ServerState, tool_name: str):
    mcp = create_server(state)
    tool = await mcp.get_tool(tool_name)
    assert tool is not None
    assert isinstance(tool, FunctionTool)
    return tool.fn


class TestGetPollStatus:
    async def test_no_timeout_line_before_any_attempt(self, tmp_path: Path) -> None:
        # LocalRelay (the default test relay) never appends the line at
        # all; a fresh NatsRelay with zero attempts must not either — an
        # empty "0 timeout(s) / 0 request(s)" line would be noise, not
        # signal.
        state = _make_state(tmp_path)
        relay = NatsRelay(url="nats://localhost:4222", stream_prefix="biff-dev")
        object.__setattr__(state, "relay", relay)
        fn = await _get_tool_fn(state, "get_poll_status")
        result = await fn()
        assert "NATS relay:" not in result

    async def test_timeout_line_reports_cumulative_counts(self, tmp_path: Path) -> None:
        # This line is the server-side record that lets an
        # operator measure the real timeout rate instead of relying on
        # which timeouts happened to be noticed client-side.
        state = _make_state(tmp_path)
        relay = NatsRelay(url="nats://localhost:4222", stream_prefix="biff-dev")
        for _ in range(20):
            relay._health.record_attempt()
        relay._health.record_timeout_attempt()
        relay._health.record_timeout("read_messages", is_connected=True)
        object.__setattr__(state, "relay", relay)
        fn = await _get_tool_fn(state, "get_poll_status")
        result = await fn()
        assert "NATS relay: 1 timeout(s) / 20 request(s) since server start" in result
