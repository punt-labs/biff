"""``Checkout.off`` follows the enablement markers only when given them."""

from __future__ import annotations

import asyncio
import os
import threading
from collections.abc import Iterator
from functools import partial
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from biff.mcp.checkout import Checkout
from biff.wire._stdlib import is_enabled


@pytest.mark.parametrize("dormant", [True, False])
def test_a_fixed_checkout_is_off_when_dormant(*, dormant: bool) -> None:
    assert Checkout.fixed(None, dormant=dormant).off is dormant


@pytest.mark.parametrize("enabled", [True, False])
def test_a_following_checkout_is_off_when_not_enabled(*, enabled: bool) -> None:
    assert Checkout.following(None, lambda: enabled).off is not enabled


def test_the_markers_are_read_each_time() -> None:
    enabled = [True]
    checkout = Checkout.following(None, lambda: enabled[0])

    first = checkout.off
    enabled[0] = False

    assert (first, checkout.off) == (False, True)


def test_a_fixed_checkout_does_not_follow_enablement() -> None:
    assert Checkout.fixed(None, dormant=True).follow_enablement is False


def test_a_following_checkout_follows_enablement() -> None:
    assert Checkout.following(None, lambda: True).follow_enablement is True


@pytest.fixture
def unreadable_markers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Path]:
    """Return a checkout whose enablement directory biff may not search."""
    if os.geteuid() == 0:
        pytest.skip("root reads any directory")
    monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "enabled").write_text("")
    directory.chmod(0)
    yield tmp_path
    directory.chmod(0o700)


def test_an_unreadable_marker_is_not_read_as_off(unreadable_markers: Path) -> None:
    checkout = Checkout.following(
        unreadable_markers, partial(is_enabled, unreadable_markers)
    )

    with pytest.raises(ToolError) as raised:
        _ = checkout.off

    assert str(unreadable_markers / ".punt-labs" / "biff") in str(raised.value)


def test_an_unreadable_marker_is_a_tool_error(unreadable_markers: Path) -> None:
    checkout = Checkout.following(
        unreadable_markers, partial(is_enabled, unreadable_markers)
    )

    with pytest.raises(ToolError):
        _ = checkout.off


def test_the_same_marker_readable_means_on(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)
    directory = tmp_path / ".punt-labs" / "biff"
    directory.mkdir(parents=True)
    (directory / "enabled").write_text("")

    assert Checkout.following(tmp_path, partial(is_enabled, tmp_path)).off is False


def test_a_pin_answers_in_the_task_that_took_it() -> None:
    async def scenario() -> bool:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        with checkout.pinned():
            enabled[0] = False
            return checkout.off

    assert asyncio.run(scenario()) is False


def test_a_reserved_reading_is_taken_by_its_first_reader() -> None:
    async def scenario() -> tuple[bool, bool]:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        with checkout.reserved():
            enabled[0] = False  # changes while the call waits its turn
            first = checkout.off
            enabled[0] = True
            with checkout.pinned() as pinned:
                return first, pinned

    assert asyncio.run(scenario()) == (True, True)


def test_a_loop_callback_scheduled_in_a_pin_reads_the_markers_afresh() -> None:
    async def scenario() -> bool:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        answer: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        with checkout.pinned():
            asyncio.get_running_loop().call_soon(
                lambda: answer.set_result(checkout.off)
            )
        enabled[0] = False
        return await answer

    assert asyncio.run(scenario()) is True


def test_a_thread_still_running_after_its_pin_reads_the_markers_afresh() -> None:
    async def scenario() -> bool:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        released = threading.Event()

        def late() -> bool:
            released.wait(5)
            return checkout.off

        with checkout.pinned():
            work = asyncio.ensure_future(asyncio.to_thread(late))
        enabled[0] = False
        released.set()
        return await work

    assert asyncio.run(scenario()) is True


def test_a_worker_thread_inside_a_pin_answers_with_the_pin() -> None:
    async def scenario() -> bool:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        with checkout.pinned():
            enabled[0] = False
            return await asyncio.to_thread(lambda: checkout.off)

    assert asyncio.run(scenario()) is False


def test_a_task_spawned_inside_a_pin_reads_the_markers_afresh() -> None:
    async def scenario() -> bool:
        enabled = [True]
        checkout = Checkout.following(None, lambda: enabled[0])
        gate = asyncio.Event()

        async def child() -> bool:
            await gate.wait()
            return checkout.off

        with checkout.pinned():
            task = asyncio.create_task(child())
        enabled[0] = False
        gate.set()
        return await task

    assert asyncio.run(scenario()) is True
