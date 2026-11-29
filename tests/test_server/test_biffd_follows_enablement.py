"""A daemon-held server follows the checkout's activation live, as any server does."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

import pytest
from fastmcp.client.transports import FastMCPTransport
from fastmcp.exceptions import ToolError
from mcp.shared.exceptions import MCPError

from biff.models import BiffConfig
from biff.relay import LocalRelay
from biff.server import state as state_module
from biff.server.app import create_server
from biff.server.process_session import PROCESS_SESSION
from biff.server.state import ServerState
from biff.server.tools._activity import DISABLED_NOTICE
from biff.session_registry import register_session
from biff.session_routing import SessionRouting
from biff.testing.caller import StampedClient, caller_for
from tests._state import create_state


class _Switch:
    """The activation the checkout has now."""

    def __init__(self) -> None:
        self.on = True

    def __call__(self, repo_root: Path | None) -> bool:
        del repo_root
        return self.on


@pytest.fixture
def switch(monkeypatch: pytest.MonkeyPatch) -> _Switch:
    flip = _Switch()
    monkeypatch.setattr(state_module, "is_enabled", flip)
    return flip


@pytest.fixture
def state(tmp_path: Path) -> ServerState:
    return create_state(
        BiffConfig(user="kai", repo_name="_test-follow"),
        tmp_path / "data",
        relay=LocalRelay(tmp_path / "data"),  # stands in for the rows biffd writes
        repo_root=tmp_path,
        unread_dir=tmp_path / "unread",
        served_by_biffd=True,
        follow_enablement=True,
    )


async def test_disabling_the_checkout_detaches_the_server_but_not_biffds_row(
    state: ServerState, switch: _Switch
) -> None:
    """Off means this process lets go; biffd's row and mail are not its to release."""
    detached: list[int] = []

    async def accepts() -> str:
        return "tty1"

    async def unbound() -> None:
        detached.append(1)

    object.__setattr__(state, "biffd_tty_name", accepts)
    object.__setattr__(state, "activation_detached", unbound)
    routing = SessionRouting("sess-1")
    await register_session(
        state.relay,
        "kai",
        routing.routing_id,
        display_name="",
        kind="human",
        hostname="h",
        pwd="/p",
        repo="_test-follow",
    )

    async with StampedClient(
        FastMCPTransport(create_server(state)), caller=caller_for("sess-1")
    ) as client:
        await client.call_tool("who", {})
        switch.on = False
        off = await client.call_tool("who", {})
        switch.on = True
        await client.call_tool("who", {})

    keys = {f"{s.user}:{s.tty}" for s in await state.relay.get_sessions()}
    logouts = [e for e in await state.relay.get_wtmp() if e.event == "logout"]
    assert (DISABLED_NOTICE in str(off), len(detached) >= 1, logouts) == (
        True,
        True,
        [],
    )
    assert routing.session_key("kai") in keys


async def test_a_detach_that_fails_halfway_still_lets_the_next_session_ask_its_name(
    state: ServerState, switch: _Switch
) -> None:
    """The feed's unbind can raise; the old session's name must not outlive it."""
    asked: list[str | None] = []

    async def names() -> str:
        asked.append(state.bound_session_id)
        return f"name-of-{state.bound_session_id}"

    async def unbind_fails() -> None:
        msg = "the connection to biffd would not close"
        raise OSError(msg)

    object.__setattr__(state, "biffd_tty_name", names)
    object.__setattr__(state, "activation_detached", unbind_fails)
    switch.on = True

    async with StampedClient(
        FastMCPTransport(create_server(state)), caller=caller_for("sess-1")
    ) as client:
        await client.call_tool("who", {})
        with suppress(ToolError, MCPError, OSError):
            await client.call_tool("who", {"_caller": caller_for("sess-2")})
        await client.call_tool("who", {"_caller": caller_for("sess-2")})

    assert (asked, PROCESS_SESSION.tty_name) == (
        ["sess-1", "sess-2"],
        "name-of-sess-2",
    )
