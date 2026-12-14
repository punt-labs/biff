"""A signalled ``biff mcp`` exits promptly and leaves its session to biffd."""

from __future__ import annotations

import signal
import time
from typing import TYPE_CHECKING, cast

import psutil
import pytest

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity
from tests.test_subprocess.test_channel_mode import _Server  # pyright: ignore[reportPrivateUsage]

if TYPE_CHECKING:
    from pathlib import Path

    from tests._biffd_process import Biffd

pytestmark = pytest.mark.subprocess

_EXIT_WITHIN = 10.0


def _gone(pids: list[int]) -> bool:
    return not any(psutil.pid_exists(pid) for pid in pids)


@pytest.mark.parametrize(
    "number",
    [signal.SIGTERM, signal.SIGINT, signal.SIGHUP],
    ids=["SIGTERM", "SIGINT", "SIGHUP"],
)
async def test_a_signal_ends_biff_mcp_and_leaves_its_session_to_biffd(
    biffd: Biffd, repo: Path, number: signal.Signals
) -> None:
    server = _Server(biffd, repo, channel_mode=False)
    try:
        server.initialize()
        server.request("tools/call", {"name": "who", "arguments": {}})
        children = [c.pid for c in psutil.Process(server.pid).children(recursive=True)]

        started = time.monotonic()
        server.send_signal(number)
        server.wait()
        took = time.monotonic() - started
        deadline = time.monotonic() + _EXIT_WITHIN
        while not _gone(children) and time.monotonic() < deadline:
            time.sleep(0.1)

        identity = ClientIdentity(
            client="cli", session_id="observer", cwd=str(repo), user="eric"
        )
        observer = await DaemonClient.connect(run_dir=biffd.run_dir, identity=identity)
        try:
            who = cast("dict[str, list[dict[str, str]]]", await observer.request("who"))
        finally:
            await observer.close()
    finally:
        server.kill()

    assert took < _EXIT_WITHIN
    assert _gone(children)
    assert server.user in {row["user"] for row in who["data"]}
