"""Fixtures for hosted NATS E2E tests.

Connects to a real hosted NATS server (Synadia Cloud or self-hosted)
using credentials from environment variables:

    BIFF_TEST_NATS_URL        — Required. e.g. "tls://connect.ngs.global"
    BIFF_TEST_NATS_TOKEN      — Token auth
    BIFF_TEST_NATS_NKEYS_SEED — Path to NKey seed file
    BIFF_TEST_NATS_CREDS      — Path to NATS credentials file

At most one auth env var should be set.

Connection budget: hosted accounts often have low connection limits
(e.g. 5 per app on Synadia Cloud starter).  This module holds two
connections at most: one session-scoped relay that purges the test
repository after each test, and the one relay each test's biffd opens.
kai and eric share that repository, so biffd serves both over one
connection, as it does any two sessions of one repository; it closes the
connection when the test's daemon stops.

All async fixtures use ``loop_scope="session"`` to match the tests'
``pytest.mark.asyncio(loop_scope="session")``.  Without this, pytest-
asyncio creates a function-scoped event loop for each fixture while the
test body runs on the session-scoped loop — deadlock.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, cast

import pytest
import pytest_asyncio

from biff.models import BiffConfig, RelayAuth
from biff.nats_relay import NatsRelay
from tests._daemon_rig import DaemonCaller, DaemonRig, running
from tests._transcripts import save_if_marked

if TYPE_CHECKING:
    from pathlib import Path

    from biff.daemon.relays import ResolvedSession
    from biff.testing import Transcript

# The demo account is shared by every run anywhere; a repository of this run's
# own keeps another run's purge and session ends off this run's keys.
_TEST_REPO = f"_test-hosted-nats-{uuid.uuid4().hex[:8]}"
_STREAM_PREFIX = "biff-dev"


def _relay_auth_from_env() -> RelayAuth | None:
    """Build RelayAuth from environment variables."""
    token = os.environ.get("BIFF_TEST_NATS_TOKEN", "")
    nkeys_seed = os.environ.get("BIFF_TEST_NATS_NKEYS_SEED", "")
    creds = os.environ.get("BIFF_TEST_NATS_CREDS", "")
    values = {
        k: v
        for k, v in [
            ("token", token),
            ("nkeys_seed", nkeys_seed),
            ("user_credentials", creds),
        ]
        if v
    }
    if len(values) > 1:
        names = ", ".join(sorted(values))
        pytest.fail(f"Multiple NATS auth env vars set: {names} — pick one")
    if not values:
        return None
    return RelayAuth(**values)


# -- Session-scoped fixtures (2 NATS connections total) --


@pytest.fixture(scope="session")
def hosted_nats_url() -> str:
    """NATS server URL from BIFF_TEST_NATS_URL env var."""
    url = os.environ.get("BIFF_TEST_NATS_URL", "")
    if not url:
        pytest.skip("BIFF_TEST_NATS_URL not set")
    return url


@pytest.fixture(scope="session")
def hosted_nats_auth() -> RelayAuth | None:
    """Authentication from BIFF_TEST_NATS_* env vars."""
    return _relay_auth_from_env()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def purge_relay(
    hosted_nats_url: str, hosted_nats_auth: RelayAuth | None
) -> AsyncIterator[NatsRelay]:
    """Session-scoped NatsRelay that purges the test repository between tests."""
    relay = NatsRelay(
        url=hosted_nats_url,
        auth=hosted_nats_auth,
        name="biff-test-purge",
        repo_name=_TEST_REPO,
        stream_prefix=_STREAM_PREFIX,
    )
    yield relay
    await relay.close()


# -- Per-test fixtures --
# All use loop_scope="session" to match the test-level loop.


@pytest_asyncio.fixture(autouse=True, loop_scope="session")
async def _cleanup_nats(  # pyright: ignore[reportUnusedFunction]
    purge_relay: NatsRelay,
) -> AsyncIterator[None]:
    """Purge NATS data after each test for isolation.

    Purges KV keys and stream messages but keeps the bucket and
    stream intact.  Avoids propagation delays on hosted NATS servers
    that occur when rapidly deleting and recreating infrastructure.
    """
    yield
    await purge_relay.purge_data()


@pytest.fixture
def config(hosted_nats_url: str, hosted_nats_auth: RelayAuth | None) -> BiffConfig:
    """kai's configuration: the test repository on the hosted relay."""
    return BiffConfig(
        user="kai",
        repo_name=_TEST_REPO,
        relay_url=hosted_nats_url,
        relay_auth=hosted_nats_auth,
    )


@pytest_asyncio.fixture(loop_scope="session")
async def rig(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
    config: BiffConfig,
) -> AsyncIterator[DaemonRig]:
    """A biffd whose one relay is the hosted NATS server, under the dev prefix."""

    def hosted(resolved: ResolvedSession) -> NatsRelay:
        target = resolved.config
        return NatsRelay(
            url=target.relay_url or "",
            auth=target.relay_auth,
            name="biff-test-biffd",
            repo_name=target.repo_name,
            stream_prefix=_STREAM_PREFIX,
        )

    async with running(
        tmp_path, monkeypatch, hosted, repo_name=_TEST_REPO, remote=True
    ) as env:
        yield env
    save_if_marked(env.transcript, cast("pytest.Item", request.node))  # pyright: ignore[reportUnknownMemberType]


@pytest.fixture
def transcript(rig: DaemonRig) -> Transcript:
    """The transcript every client of the rig records into."""
    return rig.transcript


@pytest_asyncio.fixture(loop_scope="session")
async def kai(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """kai's MCP client, attached through biffd."""
    return await rig.attach(config)


@pytest_asyncio.fixture(loop_scope="session")
async def eric(rig: DaemonRig, config: BiffConfig) -> DaemonCaller:
    """eric's MCP client in kai's repository, attached through biffd."""
    return await rig.attach(config.model_copy(update={"user": "eric"}))
