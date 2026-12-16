"""A server started under a declared session is present before any tool call."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport

from biff.client.errors import DaemonError
from biff.integration import vox
from biff.server import app
from biff.server.server_factory import ServerFactory
from biff.server.state import ServerState
from biff.testing.caller import StampedClient
from biff.wire.frame_reply import ErrorCode
from biff.wire.models import BiffConfig
from tests._state import create_state


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-startup", poll_interval=0.05),
        unread_dir=tmp_path / "unread",
    )


@pytest.mark.parametrize("value", [None, "", "../evil", "a" * 129])
async def test_absent_or_malformed_env_session_stays_unbound(
    state: ServerState, monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", value)
    async with StampedClient(FastMCPTransport(ServerFactory.create_server(state))):
        assert state.bound_session_id is None


async def test_lifespan_exit_drains_pending_speech_tasks(
    state: ServerState, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A wall spoken just before exit must not outlive the event loop."""
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    task: asyncio.Task[None] = asyncio.create_task(asyncio.sleep(3600))
    vox._background_tasks.add(task)
    task.add_done_callback(vox._background_tasks.discard)
    async with StampedClient(FastMCPTransport(ServerFactory.create_server(state))):
        assert not task.done()
    assert task.done()


async def test_a_watcher_that_failed_is_logged_without_biffds_words(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    following = create_state(
        BiffConfig(user="kai", repo_name="_test-startup", poll_interval=0.05),
        unread_dir=tmp_path / "unread",
        repo_root=tmp_path,
        markers=lambda: True,
    )

    async def failing(self: object, state: ServerState) -> None:
        del self, state
        raise DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")

    monkeypatch.setattr(app.LiveSession, "watch_enablement", failing)
    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        async with StampedClient(
            FastMCPTransport(ServerFactory.create_server(following))
        ):
            await asyncio.sleep(0.05)  # lets the watcher fail

    assert ("session_conflict" in caplog.text, "private-login" in caplog.text) == (
        True,
        False,
    )


async def test_a_watcher_failure_is_logged_while_the_server_still_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    following = create_state(
        BiffConfig(user="kai", repo_name="_test-startup", poll_interval=0.05),
        unread_dir=tmp_path / "unread",
        repo_root=tmp_path,
        markers=lambda: True,
    )

    async def failing(self: object, state: ServerState) -> None:
        del self, state
        raise DaemonError(ErrorCode.SESSION_CONFLICT, "belongs to private-login")

    monkeypatch.setattr(app.LiveSession, "watch_enablement", failing)
    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        async with StampedClient(
            FastMCPTransport(ServerFactory.create_server(following))
        ):
            await asyncio.sleep(0.05)  # lets the watcher fail
            running = caplog.text

    assert ("session_conflict" in running, "private-login" in caplog.text) == (
        True,
        False,
    )
