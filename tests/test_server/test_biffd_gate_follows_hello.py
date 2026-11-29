"""The relay gate follows biffd's answers: a refusal closes it, an accept reopens it."""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, Final, cast

import pytest
from fastmcp.exceptions import ToolError
from nats.aio.client import Client as NatsClient

from biff.client.connection import ClientIdentity, ConnectionLostError, DaemonError
from biff.client.held_reply import HeldReply
from biff.frame_reply import ErrorCode
from biff.models import BiffConfig, RelayAuth, RelayConnectError
from biff.server.daemon_calls import DaemonCalls
from biff.server.mcp_link import McpLink
from biff.server.state_factory import StateBlueprint
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic import JsonValue

    from biff.client.connection import DaemonClient
    from biff.server.state import ServerState

_OK: Final[JsonValue] = {"text": "ok", "data": {"tty_name": "tty1"}}
_LOST: Final = ConnectionLostError("biffd closed the connection")


class _Client:
    """A connected client of biffd: each request answers, or fails, as scripted."""

    def __init__(self, script: list[Exception | None]) -> None:
        self._script = list(script)

    async def request_held(self, method: str, **params: object) -> HeldReply:
        del method, params
        failure = self._script.pop(0) if self._script else None
        if failure is not None:
            raise failure
        return HeldReply(_OK, None)

    async def close(self) -> None:
        return None


type Handshake = DaemonError | list[Exception | None]
"""One hello: refused, or accepted with the scripted answers of its connection."""


class _Daemon:
    """Stands in for biffd: each handshake is accepted or refused, as scripted.

    The link under test is the real :class:`McpLink`, so a request is answered
    over a connection only after a hello that biffd accepted, and a gate that
    reopens does so through that hello.
    """

    def __init__(self, *handshakes: Handshake) -> None:
        self._handshakes = list(handshakes)
        self.hellos = 0

    async def connect(self, identity: ClientIdentity) -> DaemonClient:
        del identity
        self.hellos += 1
        outcome = self._handshakes.pop(0)
        if isinstance(outcome, DaemonError):
            raise outcome
        return cast("DaemonClient", _Client(outcome))


def _calls(state: ServerState, daemon: _Daemon, tmp_path: Path) -> DaemonCalls:
    link = McpLink(user="kai", cwd=str(tmp_path), connect=daemon.connect)
    return DaemonCalls(state, link)


@pytest.fixture
def connects(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    dialled: list[str] = []

    async def connect(self: NatsClient, *args: object, **kwargs: object) -> None:
        del self, args
        dialled.append(str(kwargs.get("servers", "")))
        raise ConnectionRefusedError

    monkeypatch.setattr(NatsClient, "connect", connect)
    return dialled


async def test_a_refusal_after_an_accept_closes_the_gate_and_the_next_accept_opens_it(
    tmp_path: Path, connects: list[str]
) -> None:
    state = _served_state(tmp_path)
    refused = DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's")
    # hello 1 is accepted and its connection is then lost; hello 2 is refused;
    # hello 3 is accepted.
    daemon = _Daemon([None, _LOST], refused, [None])
    calls = _calls(state, daemon, tmp_path)

    await calls.ask("status")
    opened = state.relay_open
    with pytest.raises(ToolError):
        await calls.ask("who")
    closed = not state.relay_open
    with pytest.raises(RelayConnectError):
        await state.relay.get_unread_summary("kai:abc")
    after_refusal = list(connects)
    await calls.ask("status")

    assert (opened, closed, state.relay_open) == (True, True, True)
    assert (after_refusal, daemon.hellos) == ([], 3)  # reopened by a real hello


def _served_state(tmp_path: Path) -> ServerState:
    state = StateBlueprint(
        BiffConfig(
            user="kai",
            repo_name="_test-gate",
            relay_url="nats://127.0.0.1:1",
            relay_auth=RelayAuth(token="tok-gate-0123456789"),
        ),
        tmp_path / "data",
        create_state(BiffConfig(user="x", repo_name="y"), tmp_path).toggle,
        served_by_biffd=True,
    ).build()
    object.__setattr__(state, "bound_session_id", "sess-1")
    return state


_BAD = DaemonError(ErrorCode.BAD_HELLO, "refused")
_OLD = DaemonError(ErrorCode.UNSUPPORTED_VERSION, "refused")


@pytest.mark.parametrize(
    ("method", "handshakes", "stays_open"),
    [
        # a request that times out on a live connection says nothing of the hello
        ("who", [[None, TimeoutError("one ask timed out"), None]], True),
        # one that fails inside biffd, for another reason, the same
        (
            "who",
            [[None, DaemonError(ErrorCode.INTERNAL, "one request failed"), None]],
            True,
        ),
        # a lost connection that cannot be repeated is seen by the call; the next
        # request needs a new hello, which biffd accepts
        ("write", [[None, _LOST], [None]], False),
        # one that is repeated reaches a hello biffd refuses, then one it accepts
        ("who", [[None, _LOST], _BAD, [None]], False),
        ("who", [[None, _LOST], _OLD, [None]], False),
        # ... or accepts at once, and the call never saw the loss
        ("who", [[None, _LOST], [None, None]], True),
    ],
    ids=["timeout", "internal", "lost", "bad-hello", "unsupported", "repeated-ok"],
)
async def test_only_a_refusal_or_a_lost_connection_closes_the_gate(
    method: str,
    handshakes: list[Handshake],
    stays_open: bool,
    tmp_path: Path,
) -> None:
    state = _served_state(tmp_path)
    daemon = _Daemon(*handshakes)
    calls = _calls(state, daemon, tmp_path)

    await calls.ask("status")
    with suppress(ToolError):
        await calls.ask(method)
    after_failure = state.relay_open
    await calls.ask("status")

    assert (after_failure, state.relay_open) == (stays_open, True)
