"""Why biffd could not be asked is logged once, and never in another user's words."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING

import pytest
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.caller_identity import CallerIdentity
from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.models import BiffConfig
from biff.server import app
from biff.server.daemon_calls import DaemonCalls
from biff.server.daemon_descriptions import DaemonDescriptions
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink, Reply
from biff.server.relay_lifecycle import RelayLifecycle
from biff.testing.caller import caller_for
from tests._daemon_rig import DaemonCaller, DaemonRig, rig
from tests._state import create_state

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.connection import ClientIdentity, DaemonClient

__all__ = ["rig"]

_OTHER = "private-login"
_REAL_SLEEP = asyncio.sleep


def _refusal() -> DaemonError:
    return DaemonError(
        ErrorCode.SESSION_CONFLICT,
        f"session s-1 already belongs to {_OTHER} on another relay",
    )


def _wire(state: object, failure: Exception) -> list[int]:
    """Make biffd's tty name fail with *failure*; return the list of asks."""
    asks: list[int] = []

    async def ask() -> str:
        asks.append(1)
        raise failure

    object.__setattr__(state, "biffd_tty_name", ask)
    return asks


def _refused() -> ToolError:
    refusal = _refusal()
    error = ToolError(str(refusal))
    error.__cause__ = refusal
    return error


@pytest.fixture
async def kai(rig: DaemonRig) -> DaemonCaller:
    return await rig.unbound_client("kai", "_test-cause")


async def test_a_refusal_in_the_watcher_is_logged_once_per_cause_without_its_words(
    kai: DaemonCaller, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """The real ``_sync_activation`` runs: a refusal reaches the watcher's log."""
    asks = _wire(kai.state, _refused())
    live = app._LiveSession()  # pyright: ignore[reportPrivateUsage]
    live._last_caller = CallerIdentity("s-1", "a-1")  # pyright: ignore[reportPrivateUsage]

    async def quick(delay: float) -> None:
        del delay
        await _REAL_SLEEP(0)

    monkeypatch.setattr(asyncio, "sleep", quick)
    with caplog.at_level(logging.DEBUG, logger="biff"):
        task = asyncio.create_task(live.watch_enablement(kai.state))
        while len(asks) < 4:
            await _REAL_SLEEP(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    messages = [r.getMessage() for r in caplog.records]
    assert not any("Relay connection failed" in m for m in messages)
    assert sum("reconcile checkout activation" in m for m in messages) == 1
    assert _OTHER not in caplog.text


async def test_an_unreachable_biffd_is_not_said_to_have_refused(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    failure = ToolError("no biffd port file at /run/biffd.port")
    failure.__cause__ = ConnectionError("no biffd port file at /run/biffd.port")
    _wire(kai.state, failure)

    with (
        caplog.at_level(logging.WARNING, logger="biff.server.app"),
        suppress(ToolError, MCPError),
    ):
        await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})

    assert "no biffd port file at /run/biffd.port" in caplog.text
    assert "has not accepted" not in caplog.text


async def test_a_refusal_is_logged_by_its_code_and_never_its_words(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    _wire(kai.state, _refused())

    with (
        caplog.at_level(logging.WARNING, logger="biff.server.app"),
        suppress(ToolError, MCPError),
    ):
        await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})

    assert "has not accepted" in caplog.text
    assert "session_conflict" in caplog.text
    assert _OTHER not in caplog.text


async def _no_connection(_identity: ClientIdentity) -> DaemonClient:
    msg = "these tests never reach biffd"
    raise AssertionError(msg)


async def test_a_status_reply_that_is_not_an_object_is_logged_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    state = create_state(BiffConfig(user="kai", repo_name="_test-cause"), tmp_path)
    server = app.create_server(state)
    link = McpLink(user="kai", cwd="/w", connect=_no_connection)
    shown: DaemonDescriptions = McpAssembly.answer_from(link, server, state)

    async def ask(self: DaemonCalls, method: str, **params: object) -> Reply:
        del self, method, params
        return Reply(text="", data=["not", "an", "object"], error=False)

    monkeypatch.setattr(DaemonCalls, "ask", ask)
    with caplog.at_level(logging.WARNING, logger="biff.server.daemon_descriptions"):
        names = [await shown.tty_name(), await shown.tty_name()]

    said = [r for r in caplog.records if "status" in r.getMessage()]
    assert (names, len(said)) == (["", ""], 1)


async def test_a_timeout_in_a_tool_call_keeps_its_cause_and_names_biffd() -> None:
    timeout = TimeoutError("the request took 5s")

    with pytest.raises(MCPError, match="biffd") as raised:
        async with RelayLifecycle.tool_call(_Nothing()):
            raise timeout

    assert raised.value.__cause__ is timeout


class _Nothing:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> None:
        return None
