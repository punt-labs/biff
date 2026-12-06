"""A biffd refusal reaches no log at the hook, the CLI and the channel server."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast

import pytest

from biff.cli_events import EventPump
from biff.cli_link import DaemonLink
from biff.cli_talk import TalkConversation
from biff.cli_talk_view import TalkView
from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.plugins.claude_code import hook
from biff.repl_display import ReplDisplay
from biff.server.channel_server import _HandshakeOnly  # pyright: ignore[reportPrivateUsage]

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mcp.server.runner import ServerRunner
    from mcp.shared.dispatcher import DispatchContext
    from mcp.shared.transport_context import TransportContext

    from biff.cli_console import Console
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
        pump.start()
        await asyncio.wait_for(pump.wake.wait(), 5)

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
