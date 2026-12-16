"""Fixtures for NATS E2E tests.

A real in-process ``BiffDaemon`` over ``NatsRelay`` (the shared daemon rig), with one
MCP server per user in front of it, connected by in-memory transport.  Exercises the
same tool interactions as the subprocess tests with NATS as the relay backend instead
of the filesystem.

``push_rig`` is the same daemon with its own poll far slower than any latency a push
test asserts, so an arrival seen in time was carried by the push; ``sender`` is a bare
``NatsRelay`` in the test repository, a peer with no MCP server and no biffd.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, cast

import nats
import pytest

from biff.nats_relay import NatsRelay
from biff.wire.models import BiffConfig
from tests._daemon_relays import DaemonRelays
from tests._daemon_rig import (
    DaemonCaller,
    DaemonRig,
    biff_client,
    eric_client,
    eric_state,
    kai_client,
    kai_state,
    recorder,
    running,
    shared_data_dir,
    state,
    transcript,
)
from tests._transcripts import save_if_marked

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

__all__ = [
    "biff_client",
    "config",
    "daemon_relays",
    "eric",
    "eric_client",
    "eric_state",
    "kai",
    "kai_client",
    "kai_state",
    "push_rig",
    "recorder",
    "rig",
    "sender",
    "shared_data_dir",
    "state",
    "transcript",
]

_TEST_REPO = "_test-nats-e2e"
# Far above every push latency a test asserts (6 s at most, 12 s for a resubscribe),
# so biffd's own clock cannot be what found an arrival.
_PUSH_ONLY_POLL = 60.0


@pytest.fixture(autouse=True)
async def _cleanup_nats(nats_server: str) -> AsyncIterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Delete shared NATS streams after each test for full isolation.

    WORK_QUEUE consumer state can interfere across tests if only
    messages are purged.  Test nats-server is disposable.
    """
    yield
    nc = await nats.connect(nats_server)  # pyright: ignore[reportUnknownMemberType]
    js = nc.jetstream()  # pyright: ignore[reportUnknownMemberType]
    # Delete both production and dev-prefixed streams for full cleanup.
    # The names bucket (TTY reservations) is global, not repo-scoped —
    # leaving it makes ttyN climb across tests, so exact-name presence
    # assertions (tty1, tty2) fail once a second test reserves a name.
    for prefix in ("biff", "biff-dev"):
        with suppress(Exception):
            await js.delete_stream(f"{prefix}-inbox")
        with suppress(Exception):
            await js.delete_stream(f"{prefix}-wtmp")
        with suppress(Exception):
            await js.delete_key_value(f"{prefix}-sessions")  # pyright: ignore[reportUnknownMemberType]
        with suppress(Exception):
            await js.delete_key_value(f"{prefix}-names")  # pyright: ignore[reportUnknownMemberType]
    await nc.close()


@pytest.fixture(name="config")
def config(nats_server: str) -> BiffConfig:
    """The configuration of user kai, in the test repository, over NATS."""
    return BiffConfig(user="kai", repo_name=_TEST_REPO, relay_url=nats_server)


@pytest.fixture(name="daemon_relays")
def daemon_relays() -> DaemonRelays:
    """The relays biffd's pool opens, for a test that reads biffd's own connection."""
    return DaemonRelays()


@pytest.fixture(name="rig")
async def rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    config: BiffConfig,
    daemon_relays: DaemonRelays,
) -> AsyncIterator[DaemonRig]:
    """A daemon whose relays are the ``NatsRelay`` each client's config selects."""
    async with running(
        tmp_path, monkeypatch, daemon_relays, repo_name=config.repo_name
    ) as env:
        yield env
    save_if_marked(env.transcript, cast("pytest.Item", request.node))  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture(name="push_rig")
async def push_rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    config: BiffConfig,
    daemon_relays: DaemonRelays,
) -> AsyncIterator[DaemonRig]:
    """A daemon whose own poll is too slow to explain any arrival a test waits for."""
    async with running(
        tmp_path,
        monkeypatch,
        daemon_relays,
        repo_name=config.repo_name,
        poll_interval=_PUSH_ONLY_POLL,
    ) as env:
        yield env


@pytest.fixture(name="sender")
async def sender(nats_server: str, config: BiffConfig) -> AsyncIterator[NatsRelay]:
    """A bare relay in the test repository: a peer with no MCP server."""
    relay = NatsRelay(url=nats_server, repo_name=config.repo_name, name="test-sender")
    try:
        yield relay
    finally:
        await relay.close()


@pytest.fixture(name="kai")
async def kai(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """The MCP client of user kai, attached through biffd."""
    return await rig.attach(config)


@pytest.fixture(name="eric")
async def eric(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """The MCP client of user eric, in kai's repository, attached through biffd."""
    return await rig.attach(config.model_copy(update={"user": "eric"}))
