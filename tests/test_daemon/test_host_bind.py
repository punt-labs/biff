"""A tool that fails still leaves the binding following the checkout."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import cast

import pytest

from biff.client.caller_identity import CallerIdentity
from biff.daemon.mcp.host import _Binding, _State
from biff.mcp.checkout import Checkout
from biff.wire.models import BiffConfig


class _FlippingCheckout:
    """Answer ``off`` as it was when the call began, ``renewed`` as it is now."""

    off = False

    def renewed(self) -> bool:
        return True


class _RecordingBinding:
    def __init__(self, *, refollow_fails: bool = False) -> None:
        self.follows = 0
        self._refollow_fails = refollow_fails

    async def follow(self, _checkout: Checkout) -> None:
        self.follows += 1
        if self._refollow_fails and self.follows > 1:
            msg = "relay did not answer"
            raise TimeoutError(msg)

    async def confirm_previous(self) -> None:
        return None


@pytest.mark.anyio
async def test_follow_runs_again_when_the_tool_raises() -> None:
    binding = _RecordingBinding()
    state = _State(
        config=cast("BiffConfig", None),
        checkout=cast("Checkout", _FlippingCheckout()),
        repo_common_root=Path(),
        bound_session_id="s",
        binding=cast("_Binding", binding),
    )
    caller = CallerIdentity(session_id="s", agent_id="a")
    with pytest.raises(RuntimeError, match="tool failed"):
        async with state.bind(caller):
            msg = "tool failed"
            raise RuntimeError(msg)
    assert binding.follows == 2


def _state(binding: _RecordingBinding) -> _State:
    return _State(
        config=cast("BiffConfig", None),
        checkout=cast("Checkout", _FlippingCheckout()),
        repo_common_root=Path(),
        bound_session_id="s",
        binding=cast("_Binding", binding),
    )


@pytest.mark.anyio
async def test_a_failed_refollow_does_not_replace_the_tools_own_error() -> None:
    state = _state(_RecordingBinding(refollow_fails=True))
    caller = CallerIdentity(session_id="s", agent_id="a")
    with pytest.raises(RuntimeError, match="tool failed"):
        async with state.bind(caller):
            msg = "tool failed"
            raise RuntimeError(msg)


@pytest.mark.anyio
async def test_a_failed_refollow_does_not_turn_a_cancelled_call_into_a_failed_one() -> (
    None
):
    state = _state(_RecordingBinding(refollow_fails=True))
    caller = CallerIdentity(session_id="s", agent_id="a")
    started = asyncio.Event()

    async def call() -> None:
        async with state.bind(caller):
            started.set()
            await asyncio.sleep(60)

    task = asyncio.ensure_future(call())
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert task.cancelled()


@pytest.mark.anyio
async def test_a_failed_refollow_after_a_successful_tool_still_raises() -> None:
    state = _state(_RecordingBinding(refollow_fails=True))
    caller = CallerIdentity(session_id="s", agent_id="a")
    with pytest.raises(TimeoutError, match="relay did not answer"):
        async with state.bind(caller):
            pass
