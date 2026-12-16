"""A session biffd holds takes its tty name from biffd, again on each new session."""

from __future__ import annotations

import logging
import traceback
from contextlib import suppress

import pytest
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.client.errors import DaemonError
from biff.server.app import UNNAMED_AFTER_CALLS
from biff.server.process_session import PROCESS_SESSION
from biff.server.state import ServerState
from biff.testing.caller import caller_for
from biff.wire.frame_reply import ErrorCode
from tests._daemon_rig import DaemonCaller, DaemonRig, rig

__all__ = ["rig"]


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
async def kai(rig: DaemonRig) -> DaemonCaller:
    return await rig.unbound_client("kai", "_test-naming")


def _wire(state: ServerState, *answers: str | Exception) -> _Biffd:
    biffd = _Biffd(state, list(answers))
    object.__setattr__(state, "biffd_tty_name", biffd)
    return biffd


async def _call(kai: DaemonCaller, *sessions: str) -> list[str | None]:
    """Call ``who`` as each session in turn; return the tty name after each."""
    names: list[str | None] = []
    for session in sessions:
        with suppress(ToolError, MCPError):  # a refused call is under test
            await kai.client.call_tool("who", {"_caller": caller_for(session)})
        names.append(PROCESS_SESSION.tty_name)
    return names


async def test_a_session_with_no_row_is_not_named_and_is_asked_again(
    kai: DaemonCaller,
) -> None:
    """No row answers "": nothing is applied, and the next call asks again."""
    _wire(kai.state, "", "tty7")

    names = await _call(kai, "sess-1", "sess-1")

    assert names == ["", "tty7"]


async def test_a_new_session_after_a_clear_is_named_again(kai: DaemonCaller) -> None:
    biffd = _wire(kai.state, "first", "second")

    names = await _call(kai, "sess-1", "sess-2")

    assert (names, biffd.asked) == (["first", "second"], ["sess-1", "sess-2"])


async def test_a_biffd_that_will_not_answer_is_asked_once_per_call_and_said_once(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    down = ToolError("biffd is not running")
    biffd = _wire(kai.state, down)

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(kai, "sess-1", "sess-1", "sess-1")

    said = [r for r in caplog.records if r.name == "biff.server.app"]
    assert (len(biffd.asked), len(said)) == (3, 1)


async def test_a_cause_that_came_back_after_a_success_is_said_again(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    down = ToolError("biffd is not running")
    _wire(kai.state, down, "tty1", down)

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(kai, "sess-1", "sess-1", "sess-2")

    said = [r for r in caplog.records if r.name == "biff.server.app"]
    assert len(said) == 2


async def test_a_new_session_that_biffd_has_not_named_does_not_keep_the_old_name(
    kai: DaemonCaller,
) -> None:
    """After /clear the status line must not wear the previous session's name."""
    _wire(kai.state, "first", ToolError("biffd is not running"))

    names = await _call(kai, "sess-1", "sess-2")

    assert names == ["first", ""]


async def test_a_session_biffd_never_names_is_said_once_after_several_calls(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    _wire(kai.state, "")

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(kai, *["sess-1"] * (UNNAMED_AFTER_CALLS + 3))

    said = [r for r in caplog.records if "no tty name" in r.getMessage()]
    assert len(said) == 1


async def test_a_session_named_before_the_limit_is_not_said_to_be_unnamed(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    _wire(kai.state, "", "tty1")

    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        await _call(kai, *["sess-1"] * (UNNAMED_AFTER_CALLS + 3))

    assert not [r for r in caplog.records if "no tty name" in r.getMessage()]


async def test_a_local_failure_raised_while_a_refusal_unwound_logs_no_words_of_biffd(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    try:
        try:
            raise DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")
        except DaemonError:
            msg = "while refused"
            raise ToolError(msg) from OSError("disk")
    except ToolError as failure:
        _wire(kai.state, failure)

    with caplog.at_level(logging.DEBUG, logger="biff.server.app"):
        await _call(kai, "sess-1")

    printed = "".join(
        "".join(traceback.format_exception(record.exc_info[1]))
        for record in caplog.records
        if record.exc_info is not None and record.exc_info[1] is not None
    )
    assert "private-login" not in printed + caplog.text
