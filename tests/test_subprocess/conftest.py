"""Fixtures for multi-process subprocess tests.

Each fixture spawns a real ``biff`` subprocess connected via stdio,
exercising the full wire protocol, CLI argument parsing, and process lifecycle.
"""

from __future__ import annotations

import sys
from collections.abc import AsyncIterator, Generator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import pytest
from fastmcp.client.transports import StdioTransport
from mcp import Client as MCPClient, StdioServerParameters

from biff.client.caller_identity import CALLER_KEY
from biff.testing import NotificationTracker, RecordingClient, Transcript
from biff.testing.caller import StampedClient, caller_for
from biff.wire.run_dir import RunDir
from tests._biffd_guard import with_token
from tests._biffd_process import Biffd, enabled_repo, running_biffd

if TYPE_CHECKING:
    from fastmcp import Client

_TRANSCRIPT_DIR = Path(__file__).parent.parent / "transcripts"


def _make_transport(user: str, home: Path, repo: Path) -> StdioTransport:
    """Build a StdioTransport that spawns ``biff mcp`` for *user*, through biffd.

    The process runs in *repo* with *home* as its home directory, so it finds the
    biffd the ``run_dir`` fixture started there, as a person's first run does.
    """
    return StdioTransport(
        command=sys.executable,
        args=["-m", "biff", "mcp", "--user", user],
        env=with_token({"HOME": str(home), "PUNT_TELEMETRY": "off"}),
        cwd=str(repo),
    )


@pytest.fixture
def shared_data_dir(tmp_path: Path, run_dir: RunDir) -> Path:
    """The home directory the spawned servers and the real biffd share."""
    assert run_dir.port_path.exists()  # biffd is up before any server starts
    return tmp_path


@pytest.fixture
def transcript(request: pytest.FixtureRequest) -> Generator[Transcript]:
    t = Transcript(title="")
    yield t
    node = cast("pytest.Item", request.node)  # pyright: ignore[reportUnknownMemberType]
    marker = node.get_closest_marker("transcript")
    if marker and t.entries:
        _TRANSCRIPT_DIR.mkdir(exist_ok=True)
        slug = node.name.replace("[", "_").replace("]", "")
        path = _TRANSCRIPT_DIR / f"{slug}.txt"
        path.write_text(t.render())


# --- Single-user subprocess fixtures ---


@pytest.fixture
async def biff_client(shared_data_dir: Path, repo: Path) -> AsyncIterator[Client[Any]]:
    """MCP client connected to a biff subprocess for user 'kai'."""
    user = "kai"
    transport = _make_transport(user, shared_data_dir, repo)
    async with StampedClient.declaring(
        caller_for(f"{user}-session"), transport
    ) as client:
        yield client


# --- Multi-user subprocess fixtures ---


@pytest.fixture
async def kai_client(shared_data_dir: Path, repo: Path) -> AsyncIterator[Client[Any]]:
    """MCP client connected to a biff subprocess for user 'kai'."""
    user = "kai"
    transport = _make_transport(user, shared_data_dir, repo)
    async with StampedClient.declaring(
        caller_for(f"{user}-session"), transport
    ) as client:
        yield client


@pytest.fixture
def modern_kai_client(shared_data_dir: Path, repo: Path) -> MCPClient:
    """Build a modern client to enter and exit in the same test task."""
    transport = _make_transport("kai", shared_data_dir, repo)
    return MCPClient(
        StdioServerParameters(
            command=transport.command,
            args=transport.args,
            env=transport.env,
            cwd=transport.cwd,
        )
    )


@pytest.fixture
async def legacy_kai_client(
    shared_data_dir: Path, repo: Path
) -> AsyncIterator[tuple[Client[Any], NotificationTracker]]:
    """Connect a handshake client whose server first attaches on a tool call."""
    transport = _make_transport("kai", shared_data_dir, repo)
    transport.env = {**(transport.env or {}), "CLAUDE_CODE_SESSION_ID": ""}
    tracker = NotificationTracker()
    async with StampedClient(
        transport, message_handler=tracker, mode="legacy"
    ) as client:
        yield client, tracker


@pytest.fixture
def second_kai_client(shared_data_dir: Path, repo: Path) -> Client[Any]:
    """A second, unentered client of user 'kai', in a session of its own."""
    transport = _make_transport("kai", shared_data_dir, repo)
    return StampedClient.declaring(caller_for("kai-second-session"), transport)


@pytest.fixture
async def eric_client(shared_data_dir: Path, repo: Path) -> AsyncIterator[Client[Any]]:
    """MCP client connected to a biff subprocess for user 'eric'."""
    transport = _make_transport("eric", shared_data_dir, repo)
    async with StampedClient.declaring(caller_for("eric-session"), transport) as client:
        yield client


@dataclass
class _OwnSession(RecordingClient):
    """A recording client whose every call declares its own user's session.

    biffd keys a session by its id, so two users cannot share the default one.
    """

    async def call(self, tool_name: str, **kwargs: object) -> str:
        kwargs.setdefault(CALLER_KEY, caller_for(f"{self.user}-session"))
        return await super().call(tool_name, **kwargs)


@pytest.fixture
async def kai(
    kai_client: Client[Any],
    transcript: Transcript,
) -> RecordingClient:
    """Recording client for kai over subprocess."""
    return _OwnSession(client=kai_client, transcript=transcript, user="kai")


@pytest.fixture
async def eric(
    eric_client: Client[Any],
    transcript: Transcript,
) -> RecordingClient:
    """Recording client for eric over subprocess."""
    return _OwnSession(client=eric_client, transcript=transcript, user="eric")


# --- Real biffd process ---


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository, with biff enabled, the daemon can resolve."""
    return enabled_repo(tmp_path)


@pytest.fixture
def biffd_environment() -> dict[str, str]:
    """Variables biffd is started with, as a client that starts it would pass them."""
    return {}


@pytest.fixture
def biffd(tmp_path: Path, biffd_environment: dict[str, str]) -> Iterator[Biffd]:
    """A real ``biff daemon serve`` process in a throwaway home directory."""
    with running_biffd(tmp_path, biffd_environment) as daemon:
        yield daemon


@pytest.fixture
def run_dir(biffd: Biffd) -> RunDir:
    """The run directory of the real biffd process."""
    return biffd.run_dir
