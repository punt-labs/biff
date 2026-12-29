"""``biff watch`` prints one JSON line per arrival summary biffd pushes."""

from __future__ import annotations

import asyncio
import json
import os
import select
import signal
from typing import TYPE_CHECKING, cast
from unittest.mock import Mock

import pytest

from biff.cli.daemon import DaemonCommand
from biff.cli.watch import WatchCommand

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.test_daemon.conftest import Harness

_WAIT = 5.0


class Lines:
    """Collects the lines a watcher prints and lets a test wait for the next."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self.seen: list[dict[str, object]] = []

    def __call__(self, line: str) -> None:
        self._queue.put_nowait(line)

    async def next(self) -> dict[str, object]:
        line = await asyncio.wait_for(self._queue.get(), timeout=_WAIT)
        parsed = cast("dict[str, object]", json.loads(line))
        self.seen.append(parsed)
        return parsed


def _watcher(
    harness: Harness,
    out: Callable[[str], None],
    reader_present: Callable[[], bool] = lambda: True,
) -> WatchCommand:
    command = DaemonCommand(
        user_override="kai",
        session_ref=None,
        run_dir=harness.run_dir,
        nudge=lambda: harness.daemon.port,
    )
    return WatchCommand(command, out, reader_present)


async def test_a_message_arrives_as_a_mail_line(harness: Harness, repo: Path) -> None:
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    first = await lines.next()
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("write", to="kai", message="secret body")
    second = await lines.next()
    task.cancel()
    assert (first["kind"], first["data"]) == ("unread", {"count": 0})
    assert second["kind"] == "mail"
    assert "secret body" not in json.dumps(second)


async def test_a_wall_arrives_as_a_wall_line(harness: Harness, repo: Path) -> None:
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("wall", message="deploy freeze", duration="1h")
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    kinds = [(await lines.next())["kind"], (await lines.next())["kind"]]
    task.cancel()
    assert kinds == ["unread", "wall"]


async def test_reconnecting_watcher_skips_old_wall_but_receives_new_mail(
    harness: Harness, repo: Path
) -> None:
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("wall", message="first", duration="1h")
    for number, watcher in enumerate(("pi-one", "pi-one", "pi-two")):
        if number == 1:
            command = DaemonCommand(
                user_override="kai",
                session_ref=None,
                run_dir=harness.run_dir,
                nudge=lambda: harness.daemon.port,
            )
            reply = await command.call("talk_read", hold=True)
            await reply.deliver(lambda _result: None)
        lines = Lines()
        task = asyncio.create_task(_watcher(harness, lines).run(client_id=watcher))
        try:
            assert (await lines.next())["kind"] == "unread"
            if number == 1:
                # A replay would occupy the next sequence, blocking this mail.
                await eric.request("write", to="kai", message="after reconnect")
                assert await lines.next() == {"seq": 2, "kind": "mail", "data": None}
            else:
                assert await lines.next() == {"seq": 1, "kind": "wall", "data": None}
            await asyncio.sleep(0.1)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.usefixtures("repo")
async def test_duplicate_watch_explains_possible_cursor_conflict(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = Lines()
    first = asyncio.create_task(_watcher(harness, lines).run(client_id="shared"))
    try:
        await lines.next()
        code = await asyncio.wait_for(
            _watcher(harness, Lines()).run(client_id="shared"), _WAIT
        )
        assert code == 1
        assert "already in use" in capsys.readouterr().err
    finally:
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)


async def test_watch_never_prints_wall_content(harness: Harness, repo: Path) -> None:
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("wall", message="private wall", duration="1h")
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    try:
        await lines.next()
        assert await lines.next() == {"seq": 1, "kind": "wall", "data": None}
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.usefixtures("repo")
async def test_each_line_is_seq_kind_and_data_only(harness: Harness) -> None:
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    first = await lines.next()
    task.cancel()
    assert sorted(first) == ["data", "kind", "seq"]


async def test_two_watchers_both_get_every_event(harness: Harness, repo: Path) -> None:
    one, two = Lines(), Lines()
    tasks = [
        asyncio.create_task(_watcher(harness, one).run()),
        asyncio.create_task(_watcher(harness, two).run()),
    ]
    await one.next()
    await two.next()
    eric = await harness.connect("s-eric", "eric", cwd=str(repo))
    await eric.request("write", to="kai", message="x")
    first, second = await one.next(), await two.next()
    for task in tasks:
        task.cancel()
    assert (first["kind"], second["kind"]) == ("mail", "mail")
    assert first["data"] == second["data"]  # the same arrival, seen twice


@pytest.mark.usefixtures("repo")
async def test_sigterm_ends_the_watch_with_exit_zero(harness: Harness) -> None:
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    await lines.next()
    os.kill(os.getpid(), signal.SIGTERM)
    assert await asyncio.wait_for(task, timeout=_WAIT) == 0


def test_watch_detects_reader_departure_without_another_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    poller = Mock(wraps=select.poll())
    monkeypatch.setattr(select, "poll", lambda: poller)
    reader, writer = os.pipe()
    with os.fdopen(writer, "w") as output:
        monkeypatch.setattr("sys.stdout", output)
        try:
            assert WatchCommand._stdout_has_reader()
            poller.register.assert_called_once_with(writer, select.POLLOUT)
        finally:
            os.close(reader)
        assert not WatchCommand._stdout_has_reader()


@pytest.mark.usefixtures("repo")
async def test_a_closed_stdout_ends_the_watch_quietly_with_exit_zero(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    def closed(_line: str) -> None:
        raise BrokenPipeError

    code = await asyncio.wait_for(_watcher(harness, closed).run(), timeout=_WAIT)
    assert (code, capsys.readouterr().err) == (0, "")


@pytest.mark.usefixtures("repo")
async def test_a_lost_connection_exits_one_and_says_why(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = Lines()
    task = asyncio.create_task(_watcher(harness, lines).run())
    await lines.next()
    await harness.daemon.stop()
    code = await asyncio.wait_for(task, timeout=_WAIT)
    assert code == 1
    assert capsys.readouterr().err.startswith("biffd connection lost: ")


@pytest.mark.usefixtures("repo")
async def test_a_daemon_that_is_down_exits_one_on_stderr(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    def down() -> int:
        msg = "biffd is not answering"
        raise ConnectionError(msg)

    command = DaemonCommand(
        user_override="kai", session_ref=None, run_dir=harness.run_dir, nudge=down
    )
    code = await WatchCommand(command, Lines()).run()
    captured = capsys.readouterr()
    assert (code, captured.out, captured.err) == (
        1,
        "",
        "Error: biffd is not answering\n",
    )


@pytest.mark.usefixtures("repo")
async def test_a_refusal_is_shown_line_by_line_without_escapes(
    harness: Harness, capsys: pytest.CaptureFixture[str]
) -> None:
    """biffd's text keeps its lines, and loses the escapes it should not carry."""

    def refused() -> int:
        msg = "biffd refused\n\x1b[31mrun: biff doctor"
        raise ConnectionError(msg)

    command = DaemonCommand(
        user_override="kai", session_ref=None, run_dir=harness.run_dir, nudge=refused
    )
    code = await WatchCommand(command, Lines()).run()
    assert (code, capsys.readouterr().err) == (
        1,
        "Error: biffd refused\n[31mrun: biff doctor\n",
    )


@pytest.mark.usefixtures("repo")
async def test_a_watch_whose_reader_left_ends_without_another_event(
    harness: Harness,
) -> None:
    lines = Lines()
    reader_there = [True]
    task = asyncio.create_task(_watcher(harness, lines, lambda: reader_there[0]).run())
    await lines.next()
    reader_there[0] = False
    assert await asyncio.wait_for(task, timeout=_WAIT) == 0
