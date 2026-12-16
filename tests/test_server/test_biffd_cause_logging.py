"""Why biffd could not be asked is logged once, and never in another user's words."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress
from typing import TYPE_CHECKING, cast

import pytest
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.client.caller_identity import CallerIdentity
from biff.client.errors import DaemonError
from biff.client.held_reply import HeldReply
from biff.marker_error import UnreadableMarkerError
from biff.server import app
from biff.server.daemon_calls import DaemonCalls
from biff.server.daemon_descriptions import DaemonDescriptions
from biff.server.mcp_assembly import McpAssembly
from biff.server.mcp_link import McpLink, Reply
from biff.server.relay_lifecycle import RelayLifecycle
from biff.server.server_factory import ServerFactory
from biff.testing.caller import caller_for
from biff.wire.frame_reply import ErrorCode
from biff.wire.models import BiffConfig
from biff.wire.session_routing import SessionRouting
from biff.wire.unloggable import UnloggableError
from tests._daemon_rig import DaemonCaller, DaemonRig, rig
from tests._state import create_state
from tests._unused import unused

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.connection import DaemonClient
    from biff.client.identity import ClientIdentity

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
    live = app.LiveSession()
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


@pytest.mark.usefixtures("tmp_path")
async def test_a_status_reply_that_is_not_an_object_is_logged_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    state = create_state(BiffConfig(user="kai", repo_name="_test-cause"))
    server = ServerFactory.create_server(state)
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


async def test_a_timeout_in_a_tool_call_keeps_its_cause_and_names_the_call() -> None:
    timeout = TimeoutError("the request took 5s")

    with pytest.raises(MCPError, match="tool call timed out") as raised:
        async with RelayLifecycle.tool_call(_Nothing()):
            raise timeout

    assert raised.value.__cause__ is timeout


class _Nothing:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *exc: object) -> None:
        return None


def _bound_descriptions(
    tmp_path: Path, link: McpLink
) -> tuple[DaemonDescriptions, object]:
    unused(tmp_path)
    state = create_state(BiffConfig(user="kai", repo_name="_test-cause"))
    state.bind(SessionRouting("s-1"), off=state.checkout.off)
    server = ServerFactory.create_server(state)
    return McpAssembly.answer_from(link, server, state), state


def _said(caplog: pytest.LogCaptureFixture) -> str:
    """Every record's message and traceback text, as a log file would hold it."""
    format_traceback = logging.Formatter().formatException
    return "\n".join(
        f"{r.getMessage()}\n{r.exc_text or ''}\n"
        f"{format_traceback(r.exc_info) if r.exc_info else ''}"
        for r in caplog.records
    )


async def test_a_refused_refresh_logs_the_code_once_and_not_the_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    link = McpLink(user="kai", cwd="/w", connect=_no_connection)

    async def refuse(self: McpLink, session_id: str, method: str) -> Reply:
        del self, session_id, method
        raise _refusal()

    monkeypatch.setattr(McpLink, "look", refuse)
    shown, _ = _bound_descriptions(tmp_path, link)

    with caplog.at_level(logging.WARNING, logger="biff.server.daemon_descriptions"):
        await shown.refresh()
        await shown.refresh()

    ours = [r for r in caplog.records if "refresh the descriptions" in r.getMessage()]
    assert (len(ours), "session_conflict" in caplog.text) == (1, True)
    assert _OTHER not in _said(caplog)


class _Refusing:
    """A connection whose mail confirmation biffd refuses."""

    async def request_held(self, method: str, **params: object) -> HeldReply:
        del method, params

        async def confirm() -> None:
            raise _refusal()

        return HeldReply({"data": None, "error": False, "text": ""}, confirm)

    async def close(self) -> None:
        return None


async def test_a_refused_mail_confirmation_logs_the_code_and_not_the_words(
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def connect(_identity: ClientIdentity) -> DaemonClient:
        return cast("DaemonClient", _Refusing())

    link = McpLink(user="kai", cwd="/w", connect=connect, settle_seconds=0.0)

    async def then() -> None:
        return None

    with caplog.at_level(logging.WARNING, logger="biff.server.mcp_link"):
        await link.read("s-1", then)
        await link.close(settle_reads=True)

    assert "mail read is not confirmed" in caplog.text
    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


class _InterruptedError(Exception):
    """A failure of this process, raised while biffd's refusal unwinds."""


def _interrupted() -> Exception:
    msg = "while closing the connection"
    return _InterruptedError(msg)


def _raise(exc: Exception) -> None:
    raise exc


def _raised_while_unwinding(refusal: DaemonError, *, because: bool) -> Exception:
    try:
        try:
            raise refusal
        except DaemonError as exc:
            if because:
                raise _interrupted() from exc
            _raise(_interrupted())
    except _InterruptedError as exc:
        return exc
    raise AssertionError


@pytest.mark.parametrize("because", [True, False])
def test_a_failure_raised_while_a_refusal_unwinds_is_given_by_the_code(
    *,
    because: bool,
) -> None:
    failure = _raised_while_unwinding(_refusal(), because=because)

    assert UnloggableError.loggable(failure) == "biffd answered session_conflict"
    assert UnloggableError.traceable(failure) is None


async def test_a_startup_that_biffd_refuses_logs_the_code_and_not_the_words(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"),
        RelayLifecycle.startup(),
    ):
        _raise(_refused())

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


@pytest.mark.parametrize("failure", [TimeoutError("took 5s"), ToolError("no port")])
async def test_a_startup_failure_that_is_not_a_refusal_keeps_its_reason(
    failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    with (
        caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"),
        RelayLifecycle.startup(),
    ):
        _raise(failure)

    (record,) = caplog.records
    assert str(failure) in record.getMessage()
    assert record.exc_info is not None


async def test_a_tool_call_timeout_is_worded_as_the_call_and_logged_with_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"),
        pytest.raises(MCPError, match="tool call timed out"),
    ):
        async with RelayLifecycle.tool_call(_Nothing()):
            raise TimeoutError("the request took 5s")

    (record,) = caplog.records
    assert record.exc_info is not None


async def test_a_status_name_that_is_not_text_logs_the_names_type(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    link = McpLink(user="kai", cwd="/w", connect=_no_connection)
    shown, _ = _bound_descriptions(tmp_path, link)

    async def ask(self: DaemonCalls, method: str, **params: object) -> Reply:
        del self, method, params
        return Reply(text="", data={"tty_name": 7}, error=False)

    monkeypatch.setattr(DaemonCalls, "ask", ask)
    with caplog.at_level(logging.WARNING, logger="biff.server.daemon_descriptions"):
        await shown.tty_name()

    assert "int" in caplog.text
    assert "dict" not in caplog.text


async def test_a_refusal_log_line_says_biffds_log_has_the_reason(
    kai: DaemonCaller, caplog: pytest.LogCaptureFixture
) -> None:
    _wire(kai.state, _refused())

    with (
        caplog.at_level(logging.WARNING, logger="biff.server.app"),
        suppress(ToolError, MCPError),
    ):
        await kai.client.call_tool("who", {"_caller": caller_for("sess-1")})

    assert "biffd's log" in caplog.text


async def test_biffds_words_reach_no_log_from_any_daemon_calling_path(
    kai: DaemonCaller,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Every path that asks biffd runs against a biffd that refuses with a name."""
    monkeypatch.setattr(McpLink, "look", _always_refused_look, raising=True)
    asks = _wire(kai.state, _refused())
    live = app.LiveSession()
    live._last_caller = CallerIdentity("s-1", "a-1")  # pyright: ignore[reportPrivateUsage]

    async def quick(delay: float) -> None:
        del delay
        await _REAL_SLEEP(0)

    with caplog.at_level(logging.DEBUG):
        # the description refresh
        link = McpLink(user="kai", cwd="/w", connect=_no_connection)
        shown, _ = _bound_descriptions(tmp_path, link)
        await shown.refresh()
        # the startup path and the call path (_take_name)
        with RelayLifecycle.startup(), suppress(ToolError):
            async with live.call(kai.state, CallerIdentity("s-1", "a-1")):
                pass
        await kai.client.call_tool(
            "who", {"_caller": caller_for("sess-1")}, raise_on_error=False
        )
        # watch_enablement
        monkeypatch.setattr(asyncio, "sleep", quick)
        task = asyncio.create_task(live.watch_enablement(kai.state))
        while len(asks) < 4:
            await _REAL_SLEEP(0)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    assert _OTHER not in _said(caplog)
    assert _OTHER not in caplog.text


async def _always_refused_look(
    self: McpLink, session_id: str, method: str, **params: object
) -> Reply:
    del self, session_id, method, params
    raise _refusal()


async def test_an_unreadable_marker_raised_while_a_refusal_unwinds_logs_the_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    marker = UnreadableMarkerError("biff cannot read /m: denied")
    marker.__context__ = _refusal()

    with (
        caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"),
        RelayLifecycle.startup(),
    ):
        _raise(marker)

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


async def test_an_unreadable_marker_at_startup_names_its_path_without_a_traceback(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with (
        caplog.at_level(logging.WARNING, logger="biff.server.relay_lifecycle"),
        RelayLifecycle.startup(),
    ):
        _raise(UnreadableMarkerError("biff cannot read /m: denied"))

    (record,) = caplog.records
    assert "biff cannot read /m: denied" in record.getMessage()
