"""The relay gate follows biffd's answers: a refusal closes it, an accept reopens it."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, cast

import pytest
from fastmcp.exceptions import ToolError
from nats.aio.client import Client as NatsClient

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.models import BiffConfig, RelayAuth, RelayConnectError
from biff.server.daemon_calls import DaemonCalls
from biff.server.mcp_link import Reply
from biff.server.state_factory import StateBlueprint
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from biff.server.mcp_link import McpLink

_OK: Final = Reply(text="ok", data={"tty_name": "tty1"})


class _Script:
    """A link whose answers are scripted: a Reply to return, an error to raise."""

    def __init__(self, *answers: Reply | Exception) -> None:
        self._answers = list(answers)

    async def ask(self, session: str, method: str, **params: object) -> Reply:
        del session, method, params
        answer = self._answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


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
    refused = DaemonError(ErrorCode.BAD_HELLO, "relay settings must equal biffd's")
    object.__setattr__(state, "bound_session_id", "sess-1")
    calls = DaemonCalls(state, cast("McpLink", _Script(_OK, refused, _OK)))

    await calls.ask("status")
    opened = state.relay_open
    with pytest.raises(ToolError):
        await calls.ask("who")
    closed = not state.relay_open
    with pytest.raises(RelayConnectError):
        await state.relay.get_unread_summary("kai:abc")
    after_refusal = list(connects)
    await calls.ask("status")
    reopened = state.relay_open

    assert (opened, closed, reopened) == (True, True, True)
    assert after_refusal == []
