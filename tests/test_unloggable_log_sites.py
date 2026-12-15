"""A biffd refusal reaches no log at the hook, the CLI and the channel server."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, cast

import pytest

from biff.cli_events import EventPump
from biff.cli_link import DaemonLink
from biff.cli_repl import ReplSession
from biff.cli_talk import TalkConversation
from biff.cli_talk_view import TalkView
from biff.client.errors import DaemonError
from biff.client.identity import ClientIdentity
from biff.frame_reply import ErrorCode
from biff.plugins.claude_code import hook
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.repl_display import ReplDisplay
from biff.server.channel_server import _HandshakeOnly  # pyright: ignore[reportPrivateUsage]
from biff.session_handle import SessionHandleStore

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping
    from pathlib import Path

    from mcp.server.runner import ServerRunner
    from mcp.shared.dispatcher import DispatchContext
    from mcp.shared.transport_context import TransportContext

    from biff.cli_console import Console
    from biff.cli_daemon import DaemonCommand
    from biff.client.connection import DaemonClient

_OTHER = "private-login"


def _refusal() -> DaemonError:
    return DaemonError(
        ErrorCode.SESSION_CONFLICT,
        f"session s-1 already belongs to {_OTHER} on another relay",
    )


def _said(caplog: pytest.LogCaptureFixture) -> str:
    """Every record's message and traceback text, as a log file would hold it."""
    format_traceback = logging.Formatter().formatException
    return "\n".join(
        f"{r.getMessage()}\n{r.exc_text or ''}\n"
        f"{format_traceback(r.exc_info) if r.exc_info else ''}"
        for r in caplog.records
    )


class _OpeningRefused:
    def open(self) -> str:
        raise _refusal()


def test_a_refused_session_open_logs_the_code_and_tells_the_model_the_words(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:

    def lifecycle(data: dict[str, object]) -> _OpeningRefused:
        del data
        return _OpeningRefused()

    monkeypatch.setattr(hook, "_lifecycle", lifecycle)
    with caplog.at_level(logging.DEBUG):
        note = hook._open_session({})  # pyright: ignore[reportPrivateUsage]

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)
    assert _OTHER in note


class _RefusingClient:
    async def request(self, method: str, **params: object) -> Mapping[str, object]:
        del method, params
        raise _refusal()


async def test_a_refused_plan_is_logged_by_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    link = DaemonLink(cast("DaemonClient", _RefusingClient()))
    with caplog.at_level(logging.DEBUG):
        await link.set_plan("talking")

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


class _EndRefused:
    async def talk_end(self) -> None:
        raise _refusal()


class _Console:
    prompt = "> "

    def complain(self, text: str) -> None:
        del text

    def say(self, text: str) -> None:
        del text


async def test_a_refused_hangup_is_logged_by_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    talk = TalkConversation(
        link=cast("DaemonLink", _EndRefused()),
        console=cast("Console", _Console()),
        view=TalkView(ReplDisplay()),
        prompt="> ",
    )
    with caplog.at_level(logging.DEBUG):
        await talk._withdraw()  # pyright: ignore[reportPrivateUsage]

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


class _PumpRefused:
    async def next_event(self) -> None:
        raise _refusal()


async def test_a_refusal_that_ends_the_event_pump_is_logged_by_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    pump = EventPump(cast("DaemonClient", _PumpRefused()))
    with caplog.at_level(logging.DEBUG):
        reader = asyncio.create_task(pump.read())
        await asyncio.wait_for(pump.wake.wait(), 5)
    await reader

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


class _InitializeRefused:
    async def on_request(self, *args: object) -> dict[str, object]:
        del args
        raise _refusal()


async def test_a_refusal_that_fails_initialize_is_logged_by_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    gate = _HandshakeOnly(cast("ServerRunner[None]", _InitializeRefused()))
    with caplog.at_level(logging.DEBUG), pytest.raises(DaemonError):
        await gate.on_request(
            cast("DispatchContext[TransportContext]", None), "initialize", None
        )

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)


class _EndClient:
    """A connected client whose ``end`` request is refused."""

    def __init__(self, code: ErrorCode) -> None:
        self._code = code

    async def request(self, method: str) -> None:
        del method
        raise DaemonError(self._code, f"session s-1 belongs to {_OTHER}")

    async def close(self) -> None:
        return None


def _closer(
    tmp_path: Path, connect: Callable[[ClientIdentity], Awaitable[DaemonClient]]
) -> DaemonSessionCloser:
    return DaemonSessionCloser(
        HookDaemon(
            connect=connect,
            unread_dir=tmp_path / "unread",
            handles=SessionHandleStore(tmp_path / "sessions"),
            deadline=5.0,
            started=time.time(),
        )
    )


def _connecting(
    code: ErrorCode,
) -> Callable[[ClientIdentity], Awaitable[DaemonClient]]:
    async def connect(_identity: ClientIdentity) -> DaemonClient:
        return cast("DaemonClient", _EndClient(code))

    return connect


def _refusing_connect(
    code: ErrorCode,
) -> Callable[[ClientIdentity], Awaitable[DaemonClient]]:
    async def connect(_identity: ClientIdentity) -> DaemonClient:
        raise DaemonError(code, f"session s-1 belongs to {_OTHER}")

    return connect


@pytest.mark.parametrize(
    ("connect", "outcome"),
    [
        (_connecting(ErrorCode.SESSION_CONFLICT), "uncertain"),
        (_connecting(ErrorCode.SESSION_REPLACED), "replaced"),
        (_refusing_connect(ErrorCode.SESSION_CONFLICT), "refused"),
        (_refusing_connect(ErrorCode.SESSION_ENDED), "fallback"),
    ],
)
async def test_the_session_closer_logs_a_refusal_by_its_code(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    connect: Callable[[ClientIdentity], Awaitable[DaemonClient]],
    outcome: str,
) -> None:
    closer = _closer(tmp_path, connect)
    with caplog.at_level(logging.DEBUG):
        got = await closer.end({"session_id": "sess-1", "cwd": str(tmp_path)})

    assert got == outcome
    assert caplog.records
    assert _OTHER not in _said(caplog)


class _TalkRefused:
    async def talk_read(self) -> None:
        raise _refusal()


async def test_the_repl_logs_a_refused_talk_read_by_its_code(
    caplog: pytest.LogCaptureFixture,
) -> None:
    session = ReplSession(
        command=cast("DaemonCommand", None),
        link=cast("DaemonLink", _TalkRefused()),
        console=cast("Console", _Console()),
    )
    with caplog.at_level(logging.DEBUG):
        await session._pull_talk()  # pyright: ignore[reportPrivateUsage]

    assert "session_conflict" in caplog.text
    assert _OTHER not in _said(caplog)
