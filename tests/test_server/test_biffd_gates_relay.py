"""A daemon-held server opens no relay connection until biffd accepted a hello.

Every tool and the channel feed run against a biffd that is down, and against one
that refuses this process's relay settings, with the NATS client's ``connect``
replaced by a recorder: there must be none.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Final

import pytest
from fastmcp.client.transports import FastMCPTransport
from nats.aio.client import Client as NatsClient

from biff.client.connection import (
    ClientIdentity,
    DaemonClient,
    DaemonError,
    DaemonUnreachableError,
)
from biff.frame_reply import ErrorCode
from biff.models import BiffConfig, RelayAuth, RelayConnectError
from biff.nats_relay import NatsRelay
from biff.relay_gate import RelayGate
from biff.server.app import create_server
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink
from biff.server.state import ServerState
from biff.server.state_factory import StateBlueprint
from biff.session_routing import SessionRouting
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

_URL: Final = "nats://127.0.0.1:1"
# Plausible arguments for each tool, so a call reaches its body.
_ARGS: Final[dict[str, dict[str, object]]] = {
    "biff": {"enabled": True},
    "biff_relay": {"url": "tls://relay.example:4222"},
    "finger": {"user": "eric"},
    "get_poll_status": {},
    "last": {},
    "mesg": {"enabled": True},
    "plan": {"message": "working"},
    "read_messages": {},
    "set_poll_interval": {"interval": "2m"},
    "talk": {"to": "eric", "message": "hi"},
    "talk_end": {},
    "talk_listen": {"timeout": 0.1},
    "talk_read": {},
    "tty": {"name": "mine"},
    "wall": {"message": "hello", "duration": "1h"},
    "who": {},
    "write": {"to": "eric", "message": "hi"},
}


async def _down(identity: ClientIdentity) -> DaemonClient:
    del identity
    msg = "biffd is not running"
    raise DaemonUnreachableError(msg)


async def _refuses(identity: ClientIdentity) -> DaemonClient:
    del identity
    raise DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's")


def _state(tmp_path: Path) -> ServerState:
    return StateBlueprint(
        BiffConfig(
            user="kai",
            repo_name="_test-gate",
            relay_url=_URL,
            relay_auth=RelayAuth(token="tok-gate-0123456789"),
        ),
        tmp_path / "data",
        create_state(BiffConfig(user="x", repo_name="y"), tmp_path).toggle,
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
    ).build()


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every NATS dial; none ever reaches the network."""
    dialled: list[str] = []

    async def connect(self: NatsClient, *args: object, **kwargs: object) -> None:
        del self, args
        dialled.append(str(kwargs.get("servers", "")))
        raise ConnectionRefusedError

    monkeypatch.setattr(NatsClient, "connect", connect)
    return dialled


@pytest.mark.parametrize("how", ["down", "refused"])
async def test_no_tool_and_no_channel_feed_opens_a_relay_before_biffd_agrees(
    how: str, tmp_path: Path, connects: list[str]
) -> None:
    state = _state(tmp_path)
    connect: Callable[[ClientIdentity], Awaitable[DaemonClient]] = (
        _down if how == "down" else _refuses
    )
    link = McpLink(user="kai", cwd="/w", connect=connect, settle_seconds=0.1)
    feed = McpAssembly.feed_channel_from(link, state)
    McpAssembly.name_session_from(link, state)
    server = create_server(state)
    McpAssembly.answer_from(link, server, state)

    async with StampedClient(
        FastMCPTransport(server), caller=caller_for("s-gate")
    ) as client:
        names = {tool.name for tool in await client.list_tools()}
        for name in sorted(names):
            args = _ARGS.get(name, {})
            with suppress(Exception):  # a refused call is the case under test
                await asyncio.wait_for(client.call_tool(name, args), 5)
        state.bind(SessionRouting("s-gate"))
        await asyncio.sleep(0.2)  # the feed has tried and failed by now
        await feed.close()

    assert (sorted(set(_ARGS) - names), connects) == ([], [])


async def test_a_closed_gate_stops_the_relay_before_it_dials_and_an_open_one_dials(
    connects: list[str],
) -> None:
    gate = RelayGate(is_open=False)
    relay = NatsRelay(url=_URL, auth=RelayAuth(token="tok-gate-0123456789"), gate=gate)

    with pytest.raises(RelayConnectError, match="biff daemon status"):
        await relay.get_unread_summary("kai:abc")
    closed = list(connects)
    gate.open()
    with pytest.raises(RelayConnectError):
        await relay.get_unread_summary("kai:abc")

    assert (closed, len(connects) > 0) == ([], True)
