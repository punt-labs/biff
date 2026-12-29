"""The real ``biff watch`` process prints arrivals from a real daemon."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING, cast

import pytest

from biff.client.connection import DaemonClient
from biff.client.identity import ClientIdentity

if TYPE_CHECKING:
    from pathlib import Path

    from biff.wire.run_dir import RunDir

pytestmark = pytest.mark.subprocess

_EXIT_TIMEOUT = 15


def _next_line(watch: subprocess.Popen[str]) -> dict[str, object]:
    assert watch.stdout is not None
    return cast("dict[str, object]", json.loads(watch.stdout.readline()))


async def test_biff_watch_prints_each_arrival_and_ends_on_sigterm(
    run_dir: RunDir, repo: Path, tmp_path: Path
) -> None:
    env = {**os.environ, "HOME": str(tmp_path), "PUNT_TELEMETRY": "off"}
    watch = subprocess.Popen(
        [sys.executable, "-m", "biff", "--user", "kai", "watch"],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    eric = await DaemonClient.connect(
        run_dir=run_dir,
        identity=ClientIdentity(
            client="cli", session_id="s-eric", cwd=str(repo), user="eric"
        ),
    )
    try:
        first = _next_line(watch)
        await eric.request("write", to="kai", message="secret body")
        second = _next_line(watch)
        watch.send_signal(signal.SIGTERM)
        out, err = watch.communicate(timeout=_EXIT_TIMEOUT)
    finally:
        watch.kill()
        await eric.close()
    assert (first["kind"], second["kind"]) == ("unread", "mail")
    assert (watch.returncode, out, err) == (0, "", "")


@pytest.mark.usefixtures("run_dir")
async def test_watch_cursor_survives_talk_read_and_process_restart(
    run_dir: RunDir, repo: Path, tmp_path: Path
) -> None:
    env = {**os.environ, "HOME": str(tmp_path), "PUNT_TELEMETRY": "off"}
    cli = [sys.executable, "-m", "biff", "--user", "kai"]
    eric = await DaemonClient.connect(
        run_dir=run_dir,
        identity=ClientIdentity(
            client="cli", session_id="s-eric", cwd=str(repo), user="eric"
        ),
    )
    try:
        await eric.request("wall", message="private", duration="1h")
        for number, kind in enumerate(("wall", "mail"), 1):
            if number == 2:
                # A local relay refuses Talk after the held read attaches a run.
                talk = await asyncio.to_thread(
                    subprocess.run,
                    [*cli, "session", "talk-read"],
                    cwd=repo,
                    env=env,
                    timeout=45,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                assert "NATS" in talk.stderr, talk
                await eric.request("write", to="kai", message="after restart")
            watch = await asyncio.create_subprocess_exec(
                *cli,
                "watch",
                "--client-id",
                "pi-one",
                cwd=repo,
                env=env,
                stdout=asyncio.subprocess.PIPE,
            )
            try:
                assert watch.stdout is not None
                async with asyncio.timeout(45):
                    assert json.loads(await watch.stdout.readline())["kind"] == "unread"
                    notice = json.loads(await watch.stdout.readline())
                    assert notice == {"seq": number, "kind": kind, "data": None}
            finally:
                if watch.returncode is None:
                    watch.terminate()
                await asyncio.wait_for(watch.wait(), _EXIT_TIMEOUT)
    finally:
        await eric.close()


@pytest.mark.usefixtures("run_dir")
async def test_biff_watch_ends_when_its_reader_leaves_even_with_no_event(
    repo: Path, tmp_path: Path
) -> None:
    env = {**os.environ, "HOME": str(tmp_path), "PUNT_TELEMETRY": "off"}
    watch = subprocess.Popen(
        [sys.executable, "-m", "biff", "--user", "kai", "watch"],
        cwd=repo,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _next_line(watch)  # what `biff watch | head -n 1` reads
        assert watch.stdout is not None
        watch.stdout.close()
        status = watch.wait(timeout=_EXIT_TIMEOUT)
    finally:
        watch.kill()
        watch.wait()
        assert watch.stderr is not None
        watch.stderr.close()
    assert status == 0
