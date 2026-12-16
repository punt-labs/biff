"""Closing one daemon-transport MCP server leaves the session biffd holds.

Two real ``biff mcp`` servers share a repository and a real biffd.  A server that
exits must not delete the presence row of its session, and must not leave a
sentinel behind for another process to turn into a delete.
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final, Protocol

import psutil
import pytest
from fastmcp.client.transports import StdioTransport

from biff.nats_relay import NatsRelay
from biff.testing.caller import StampedClient, caller_for
from biff.wire.git_repo import get_repo_slug, sanitize_repo_name
from biff.wire.models import WallPost
from biff.wire.session_routing import SessionRouting
from biff.wire.unread import read_session_unread
from tests._biffd_guard import with_token

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable
    from pathlib import Path

pytestmark = [
    pytest.mark.subprocess,
    pytest.mark.nats_local,
    pytest.mark.usefixtures("biffd"),
]

_PATIENCE: Final = 30.0


@pytest.fixture
def biffd_environment(nats_server: str) -> dict[str, str]:
    return {"BIFF_RELAY_URL": nats_server}


def _repo_name(repo: Path) -> str:
    return sanitize_repo_name(get_repo_slug(repo) or repo.name)


@pytest.fixture
async def watcher(nats_server: str, repo: Path) -> AsyncIterator[NatsRelay]:
    """A client of the relay biffd and the servers share, outside all of them."""
    relay = NatsRelay(url=nats_server, repo_name=_repo_name(repo))
    yield relay
    await relay.close()


def _server(home: Path, repo: Path, relay_url: str) -> StdioTransport:
    # No transport is named: this is the launch the plugin makes, so biffd is
    # the default.
    return StdioTransport(
        command=sys.executable,
        args=["-m", "biff", "mcp", "--user", "kai"],
        env=with_token(
            {
                "HOME": str(home),
                "PUNT_TELEMETRY": "off",
                "BIFF_RELAY_URL": relay_url,
            }
        ),
        cwd=str(repo),
    )


async def _keys(watcher: NatsRelay) -> set[str]:
    return {f"{s.user}:{s.tty}" for s in await watcher.get_sessions()}


async def _logouts(watcher: NatsRelay, key: str) -> list[str]:
    """The logout events the relay holds for *key*: only a session's end writes one."""
    events = await watcher.get_wtmp(count=100)
    return [
        e.session_key for e in events if e.event == "logout" and e.session_key == key
    ]


class _Exiting(Protocol):
    """The part of ``psutil.Process`` this test uses to see a server exit.

    types-psutil annotates ``Process.wait`` with ``_typeshed.FloatInt``, which
    pyright's bundled typeshed does not define yet, so the stub's own signature
    reads as partly unknown.  This states it.
    """

    def terminate(self) -> None: ...
    def wait(self, timeout: float | None = None) -> int | None: ...


def _servers() -> set[psutil.Process]:
    """The ``biff mcp`` processes this test started."""
    mine = psutil.Process().children(recursive=True)
    return {p for p in mine if "mcp" in p.cmdline() and "biff" in p.cmdline()}


def _the_new_server(others: set[psutil.Process]) -> _Exiting:
    """The one ``biff mcp`` process started since *others* was listed."""
    (found,) = _servers() - others
    return found


def _sentinels(home: Path, repo: Path, key: str) -> list[Path]:
    """The shutdown sentinels naming *key*: none may exist, biffd owns shutdown."""
    where = home / ".punt-labs" / "biff" / "sentinels" / _repo_name(repo)
    if not where.is_dir():
        return []
    return [p for p in where.iterdir() if p.is_file() and p.read_text() == key]


async def _until(done: Callable[[], bool], what: str) -> None:
    """Wait, within the patience, for *done* to be true."""
    deadline = time.monotonic() + _PATIENCE
    while not done():
        assert time.monotonic() < deadline, what
        await asyncio.sleep(0.1)


def _shows(home: Path, session_id: str, text: str) -> bool:
    """Whether the session's status file shows *text*, so a feed pass ran for it."""
    path = SessionRouting(session_id).unread_path(
        home / ".punt-labs" / "biff" / "unread"
    )
    shown = read_session_unread(path)
    return shown is not None and any(text in i.text for i in shown.display_items)


async def test_a_servers_exit_leaves_its_row_while_a_sibling_runs_its_passes(
    shared_data_dir: Path, repo: Path, nats_server: str, watcher: NatsRelay
) -> None:
    key_a = SessionRouting("a-session").session_key("kai")
    async with StampedClient.declaring(
        caller_for("b-session"), _server(shared_data_dir, repo, nats_server)
    ) as sibling:
        await sibling.call_tool("plan", {"message": "sibling"})
        others = _servers()
        async with StampedClient.declaring(
            caller_for("a-session"), _server(shared_data_dir, repo, nats_server)
        ) as closing:
            await closing.call_tool("plan", {"message": "closing"})
            before = key_a in await _keys(watcher)
            closing_server = _the_new_server(others)
            # What Claude Code does to its servers when the window closes.
            closing_server.terminate()
            closing_server.wait(timeout=_PATIENCE)
        # The server has exited.  A wall reaches the sibling through biffd's feed;
        # once the sibling shows it, a pass has run after the close, so anything
        # the close left behind that was going to act has acted.
        now = datetime.now(UTC)
        await watcher.set_wall(
            WallPost(
                text="settle",
                from_user="kai",
                posted_at=now,
                expires_at=now + timedelta(hours=1),
            )
        )
        await _until(
            lambda: _shows(shared_data_dir, "b-session", "settle"),
            "the sibling made no pass after the close",
        )
        after = key_a in await _keys(watcher)
        logouts = await _logouts(watcher, key_a)
        left = _sentinels(shared_data_dir, repo, key_a)

    assert (before, after, logouts, left) == (True, True, [], [])
