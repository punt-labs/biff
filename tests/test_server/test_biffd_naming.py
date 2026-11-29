"""A session biffd holds takes its tty name from biffd, again on each new session."""

from __future__ import annotations

import logging
from contextlib import suppress
from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.models import BiffConfig
from biff.server.app import create_server
from biff.server.process_session import PROCESS_SESSION
from biff.server.state import ServerState
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state


class _Biffd:
    """Stands in for biffd's answer to "what is this session's tty name?"."""

    def __init__(self, state: ServerState, answers: list[str | Exception]) -> None:
        self._state = state
        self._answers = answers
        self.asked: list[str | None] = []

    async def __call__(self) -> str:
        self.asked.append(self._state.bound_session_id)
        answer = self._answers.pop(0) if len(self._answers) > 1 else self._answers[0]
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-naming"),
        tmp_path / "data",
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
    )


def _wire(state: ServerState, *answers: str | Exception) -> _Biffd:
    biffd = _Biffd(state, list(answers))
    object.__setattr__(state, "biffd_tty_name", biffd)
    return biffd


async def _call(state: ServerState, *sessions: str) -> list[str | None]:
    """Call ``who`` as each session in turn; return the tty name after each."""
    names: list[str | None] = []
    async with StampedClient(FastMCPTransport(create_server(state))) as client:
        for session in sessions:
            with suppress(ToolError, MCPError):  # a refused call is under test
                await client.call_tool("who", {"_caller": caller_for(session)})
            names.append(PROCESS_SESSION.tty_name)
    return names


async def test_a_session_with_no_row_is_not_named_and_is_asked_again(
    state: ServerState,
) -> None:
    """No row answers "": nothing is applied, and the next call asks again."""
    _wire(state, "", "tty7")

    names = await _call(state, "sess-1", "sess-1")

    assert names == ["", "tty7"]


async def test_a_new_session_after_a_clear_is_named_again(state: ServerState) -> None:
    biffd = _wire(state, "first", "second")

    names = await _call(state, "sess-1", "sess-2")

    assert (names, biffd.asked) == (["first", "second"], ["sess-1", "sess-2"])


async def test_a_biffd_that_will_not_answer_is_asked_once_per_call_and_said_once(
    state: ServerState, caplog: pytest.LogCaptureFixture
) -> None:
    down = ToolError("biffd is not running")
    biffd = _wire(state, down)

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(state, "sess-1", "sess-1", "sess-1")

    said = [r for r in caplog.records if "has not accepted" in r.getMessage()]
    assert (len(biffd.asked), len(said)) == (3, 1)


async def test_a_cause_that_came_back_after_a_success_is_said_again(
    state: ServerState, caplog: pytest.LogCaptureFixture
) -> None:
    down = ToolError("biffd is not running")
    _wire(state, down, "tty1", down)

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(state, "sess-1", "sess-1", "sess-2")

    said = [r for r in caplog.records if "has not accepted" in r.getMessage()]
    assert len(said) == 2


async def test_a_new_session_that_biffd_has_not_named_does_not_keep_the_old_name(
    state: ServerState,
) -> None:
    """After /clear the status line must not wear the previous session's name."""
    _wire(state, "first", ToolError("biffd is not running"))

    names = await _call(state, "sess-1", "sess-2")

    assert names == ["first", ""]
