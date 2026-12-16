"""One decision reads the enablement markers once, and an unreadable marker is said."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Iterator
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from typing import cast

import pytest
from fastmcp.exceptions import ToolError

from biff.client.caller_identity import CallerIdentity
from biff.server import app
from biff.server.state import ServerState
from biff.wire._stdlib import is_enabled
from biff.wire.models import BiffConfig
from biff.wire.session_routing import SessionRouting
from tests._state import create_state

_ON = True
_OFF = False

_CALLER = CallerIdentity("sess-1", "main")


class _Toggling:
    """A markers reader that answers from *answers*, then repeats the last one."""

    def __init__(self, *answers: bool) -> None:
        self._answers = list(answers)
        self.reads = 0

    def __call__(self) -> bool:
        self.reads += 1
        if len(self._answers) > 1:
            return self._answers.pop(0)
        return self._answers[0]


def _state(markers: _Toggling, tmp_path: Path) -> tuple[ServerState, list[str]]:
    state = create_state(
        BiffConfig(user="kai", repo_name="r"), markers=markers, repo_root=tmp_path
    )
    bound: list[str] = []

    async def no_name() -> str:
        return ""

    object.__setattr__(state, "biffd_tty_name", no_name)

    def session_bound(routing: SessionRouting) -> None:
        bound.append(routing.session_id)

    object.__setattr__(state, "session_bound", session_bound)
    return state, bound


async def test_a_call_reads_the_markers_once(tmp_path: Path) -> None:
    markers = _Toggling(_ON)
    state, _ = _state(markers, tmp_path)
    live = app.LiveSession()

    async with live.call(state, _CALLER):
        pass

    assert markers.reads == 1


async def test_a_toggle_between_reads_cannot_split_the_decision(
    tmp_path: Path,
) -> None:
    """Enabled when the call starts, disabled by the next read: still one decision."""
    markers = _Toggling(_ON, _OFF)
    state, bound = _state(markers, tmp_path)
    live = app.LiveSession()

    async with live.call(state, _CALLER):
        pass

    assert (bound, live._attached) == (["sess-1"], True)


async def test_attach_binds_and_follows_on_the_same_answer(tmp_path: Path) -> None:
    """A toggle after the call began cannot bind a session the feed never follows."""
    markers = _Toggling(_ON, _ON, _OFF)
    state, bound = _state(markers, tmp_path)
    live = app.LiveSession()

    async with live.call(state, _CALLER):
        pass

    assert (bound, live._attached) == (["sess-1"], True)


class _Switch:
    """A markers reader whose answer the test flips at a moment it chooses."""

    def __init__(self) -> None:
        self.enabled = True

    def __call__(self) -> bool:
        return self.enabled


@pytest.mark.parametrize("reserved", [False, True])
async def test_a_checkout_disabled_while_a_repoint_waits_is_seen_by_the_new_call(
    tmp_path: Path, *, reserved: bool
) -> None:
    """Disabled during the wait for the old session's call: the new call sees it.

    *reserved* is how the caller middleware runs a call: its reading reserved
    before the call starts, and taken by the call's first reader.
    """
    switch = _Switch()
    state, bound = _state(cast("_Toggling", switch), tmp_path)
    live = app.LiveSession()
    release = asyncio.Event()
    seen: list[bool] = []

    async def first() -> None:
        async with live.call(state, _CALLER):
            await release.wait()

    async def second() -> None:
        with state.checkout.reserved() if reserved else nullcontext():
            async with live.call(state, CallerIdentity("sess-2", "main")):
                seen.append(state.checkout.off)

    holder = asyncio.create_task(first())
    while not live._in_flight:  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0)
    repointing = asyncio.create_task(second())
    while not live._repointing:  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0)
    switch.enabled = False  # disabled while the second call waits its turn
    release.set()
    await asyncio.gather(holder, repointing)

    assert seen == [True]
    assert "sess-2" not in bound
    assert live._attached is False  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def unreadable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "enabled").write_text("")
    directory.chmod(0)
    yield tmp_path
    directory.chmod(0o700)


def _unreadable_state(root: Path) -> ServerState:

    return create_state(
        BiffConfig(user="kai", repo_name="r"),
        markers=partial(is_enabled, root),
        repo_root=root,
    )


async def test_a_call_names_the_marker_biff_cannot_read(unreadable: Path) -> None:
    live = app.LiveSession()

    with pytest.raises(ToolError, match="cannot read"):
        async with live.call(_unreadable_state(unreadable), _CALLER):
            pass


async def test_the_watcher_logs_the_unreadable_path_once_and_keeps_watching(
    unreadable: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    live = app.LiveSession()
    real_sleep = asyncio.sleep

    async def quick(delay: float) -> None:
        del delay
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", quick)
    with caplog.at_level(logging.WARNING, logger="biff.server.app"):
        task = asyncio.create_task(live.watch_enablement(_unreadable_state(unreadable)))
        for _ in range(10):
            await real_sleep(0)
        still_running = not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    said = [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert still_running
    assert len(said) == 1
    assert str(unreadable / ".punt-labs" / "biff") in said[0].getMessage()
