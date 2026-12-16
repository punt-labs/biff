"""biffd over a real NATS server: repo keying and mail that is never lost.

The daemon here builds its relays with its default factory, so each session gets
a real ``NatsRelay``.  ``NatsRelay.fetch`` acks what it pulls and the work queue
deletes it, so only the daemon's outbox keeps mail the client did not receive.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, cast

import pytest

from biff.cli.daemon import DaemonCommand
from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from biff.daemon.operations.relays import ResolvedSession
from biff.daemon.operations.wire import Wire
from biff.daemon.stores.server import BiffDaemon
from biff.wire.models import BiffConfig
from biff.wire.run_dir import RunDir
from biff.wire.session_store import CliSessionStore
from tests._biffd_process import enabled_repo
from tests._resolved import without_checkout

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from pathlib import Path

    from biff.wire.frame_client import Hello

pytestmark = pytest.mark.nats_local

_WAIT = 20.0


class _Resolver:
    """One NATS server, many repos: the repo is the last part of the cwd."""

    def __init__(self, url: str, base: Path) -> None:
        self._url = url
        self._base = base

    async def resolve(self, hello: Hello) -> ResolvedSession:
        repo = hello.cwd.rsplit("/", 1)[-1]
        config = BiffConfig(user=hello.user, repo_name=repo, relay_url=self._url)
        return without_checkout(config=config, data_dir=self._base / repo)


class _Daemon:
    def __init__(self, daemon: BiffDaemon, run_dir: RunDir) -> None:
        self.daemon = daemon
        self.run_dir = run_dir
        self.clients: list[DaemonClient] = []

    async def connect(self, session_id: str, user: str, repo: str) -> DaemonClient:
        client = await DaemonClient.connect(
            run_dir=self.run_dir,
            port=self.daemon.port,
            identity=ClientIdentity(
                client="cli", session_id=session_id, cwd=f"/work/{repo}", user=user
            ),
            request_timeout=_WAIT,
        )
        self.clients.append(client)
        return client


@pytest.fixture
async def nats_daemon(
    nats_server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Daemon]:
    # The store the daemon keeps is the one a ``biff`` command finds under its home.
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    run_dir = RunDir(tmp_path / "run")
    daemon = BiffDaemon(
        run_dir=run_dir,
        port=0,
        sessions=CliSessionStore.default(),
        relays=BiffDaemon.Relays(resolver=_Resolver(nats_server, tmp_path / "data")),
        timings=BiffDaemon.Timings(
            read_budget=4000, attach_timeout=_WAIT, request_timeout=_WAIT
        ),
    )
    await daemon.start()
    env = _Daemon(daemon, run_dir)
    yield env
    for client in env.clients:
        await client.close()
    await daemon.stop()


def _bodies(result: object) -> list[str]:
    data = cast("list[dict[str, str]]", cast("dict[str, object]", result)["data"])
    return [row["body"] for row in data]


def _more(result: object) -> int:
    return cast("int", cast("dict[str, object]", result).get("more", 0))


async def test_two_repos_on_one_nats_server_keep_their_mail_apart(
    nats_daemon: _Daemon,
) -> None:
    kai = await nats_daemon.connect("s-kai", "kai", "_test-daemon-a")
    eric = await nats_daemon.connect("s-eric", "eric", "_test-daemon-b")
    assert nats_daemon.daemon.status().relay_connections == 2
    await eric.request("write", to="kai", message="for repo b only")
    assert _bodies(await kai.request("read")) == []


async def test_two_sessions_of_one_repo_share_one_nats_relay(
    nats_daemon: _Daemon,
) -> None:
    kai = await nats_daemon.connect("s-kai", "kai", "_test-daemon-a")
    eric = await nats_daemon.connect("s-eric", "eric", "_test-daemon-a")
    assert nats_daemon.daemon.status().relay_connections == 1
    await eric.request("write", to="kai", message="same repo")
    assert _bodies(await kai.request("read")) == ["same repo"]


async def test_mail_the_client_never_received_survives_on_nats(
    nats_daemon: _Daemon, monkeypatch: pytest.MonkeyPatch
) -> None:
    kai = await nats_daemon.connect("s-kai", "kai", "_test-daemon-a")
    eric = await nats_daemon.connect("s-eric", "eric", "_test-daemon-a")
    sent = [f"letter {n}" for n in range(3)]
    for body in sent:
        await eric.request("write", to="kai", message=body)

    attempted = asyncio.Event()

    async def failing_send(_wire: object, _frame: object) -> bool:
        attempted.set()  # the daemon fetched, and its reply was lost in transit
        return False

    with monkeypatch.context() as patch:
        patch.setattr(Wire, "send", failing_send)
        for _ in range(2):
            attempted.clear()
            lost = asyncio.create_task(kai.request("read"))
            await asyncio.wait_for(attempted.wait(), _WAIT)
            lost.cancel()
            await asyncio.gather(lost, return_exceptions=True)
    assert _bodies(await kai.request("read")) == sent
    assert _bodies(await kai.request("read")) == []


async def test_a_batch_limit_loses_nothing_on_nats(nats_daemon: _Daemon) -> None:
    kai = await nats_daemon.connect("s-kai", "kai", "_test-daemon-a")
    eric = await nats_daemon.connect("s-eric", "eric", "_test-daemon-a")
    sent = [f"message {n:03d} " + "x" * 200 for n in range(25)]
    for body in sent:
        await eric.request("write", to="kai", message=body)
    received: list[str] = []
    for _ in range(25):
        result = await kai.request("read")
        received += _bodies(result)
        if not _more(result):
            break
    assert received == sent


def _users(result: object) -> list[str]:
    data = cast("list[dict[str, str]]", cast("dict[str, object]", result)["data"])
    return [row["user"] for row in data]


async def test_a_shell_session_stays_in_who_after_its_command_exits_until_ended(
    nats_daemon: _Daemon, tmp_path: Path
) -> None:
    shell = enabled_repo(tmp_path)  # its name, demo, is the repo the daemon keys on
    kai = await nats_daemon.connect("s-kai", "kai", shell.name)

    def eric() -> DaemonCommand:
        return DaemonCommand(
            user_override="eric",
            session_ref=None,
            run_dir=nats_daemon.run_dir,
            nudge=lambda: nats_daemon.daemon.port,
            repo=shell,
        )

    ran = await eric().call("who")  # a command: it runs, then its process exits
    await ran.deliver(lambda _result: None)
    (record,) = CliSessionStore.default().list()
    assert "eric" in _users(await kai.request("who"))

    ended = await eric().session_end(record.tty)
    await ended.deliver(lambda _result: None)
    assert "eric" not in _users(await kai.request("who"))
