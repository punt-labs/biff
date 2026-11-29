"""A reconcile that keeps failing is logged once per cause, not every two seconds."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, cast

from biff.server import app

if TYPE_CHECKING:
    import pytest
    from fastmcp import FastMCP

    from biff.server.state import ServerState

_REAL_SLEEP = asyncio.sleep


async def _watch(
    outcomes: list[Exception | None], monkeypatch: pytest.MonkeyPatch
) -> int:
    """Run the watcher through *outcomes*, one per tick; return the passes made."""
    live = app._LiveSession()  # pyright: ignore[reportPrivateUsage]
    passes: list[int] = []
    done = asyncio.Event()

    async def sync(mcp: object, state: object) -> None:
        del mcp, state
        passes.append(1)
        if len(passes) > len(outcomes):
            done.set()
            await asyncio.Event().wait()  # nothing more to say: wait to be stopped
        outcome = outcomes[len(passes) - 1]
        if outcome is not None:
            raise outcome

    async def quick(delay: float) -> None:
        del delay
        await _REAL_SLEEP(0)

    monkeypatch.setattr(live, "_sync_activation", sync)
    monkeypatch.setattr(asyncio, "sleep", quick)
    task = asyncio.create_task(
        live.watch_enablement(
            cast("FastMCP[ServerState]", None), cast("ServerState", None)
        )
    )
    await done.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    return len(passes)


def _logged(caplog: pytest.LogCaptureFixture) -> int:
    return len(
        [r for r in caplog.records if "reconcile checkout activation" in r.getMessage()]
    )


async def test_one_persistent_failure_is_logged_once(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="biff.server.app"):
        await _watch([RuntimeError("boom")] * 6, monkeypatch)

    assert _logged(caplog) == 1


async def test_a_different_cause_is_logged_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="biff.server.app"):
        await _watch(
            [RuntimeError("a"), RuntimeError("a"), OSError("b"), OSError("b")],
            monkeypatch,
        )

    assert _logged(caplog) == 2


async def test_a_success_resets_it_so_the_same_cause_is_logged_again(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.ERROR, logger="biff.server.app"):
        await _watch([RuntimeError("a"), None, RuntimeError("a")], monkeypatch)

    assert _logged(caplog) == 2
