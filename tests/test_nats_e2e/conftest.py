"""Fixtures for NATS E2E tests.

A real in-process ``BiffDaemon`` over ``NatsRelay`` (the shared daemon rig), with one
MCP server per user in front of it, connected by in-memory transport.  Exercises the
same tool interactions as the subprocess tests with NATS as the relay backend instead
of the filesystem.
"""

from __future__ import annotations

from contextlib import suppress
from typing import TYPE_CHECKING, cast

import nats
import pytest

from biff.daemon.relays import RelayPool
from biff.models import BiffConfig
from tests._daemon_rig import (
    DaemonCaller,
    DaemonRig,
    biff_client,
    eric_client,
    eric_state,
    kai,
    kai_client,
    kai_state,
    recorder,
    running,
    shared_data_dir,
    state,
    transcript,
)
from tests._transcripts import save_if_marked
from tests.test_nats_e2e._inprocess import eric_tracked, kai_tracked

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

__all__ = [
    "biff_client",
    "config",
    "eric",
    "eric_client",
    "eric_state",
    "eric_tracked",
    "kai",
    "kai_client",
    "kai_state",
    "kai_tracked",
    "recorder",
    "rig",
    "shared_data_dir",
    "state",
    "transcript",
]

_TEST_REPO = "_test-nats-e2e"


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


@pytest.fixture(name="rig")
async def rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    config: BiffConfig,
) -> AsyncIterator[DaemonRig]:
    """A daemon whose relays are the ``NatsRelay`` each client's config selects."""
    async with running(
        tmp_path, monkeypatch, RelayPool.selecting(), repo_name=config.repo_name
    ) as env:
        yield env
    save_if_marked(env.transcript, cast("pytest.Item", request.node))  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture(name="eric")
async def eric(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """The MCP client of user eric, in kai's repository, over the same NATS server."""
    return await rig.client("eric", config=config.model_copy(update={"user": "eric"}))
