"""A tool that fails still leaves the binding following the checkout."""

from __future__ import annotations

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
    def __init__(self) -> None:
        self.follows = 0

    async def follow(self, _checkout: Checkout) -> None:
        self.follows += 1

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
