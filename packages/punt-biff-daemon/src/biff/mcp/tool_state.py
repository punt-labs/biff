"""What the messaging tools need from one MCP connection."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from pathlib import Path

    from pydantic import JsonValue

    from biff.mcp.channel_emitter import ChannelEmitter
    from biff.mcp.checkout import Checkout
    from biff.mcp.mcp_link import Action, Reply
    from biff.wire.models import BiffConfig


class ToolState(Protocol):
    """The settings and identity shared by the tools on a connection."""

    @property
    def config(self) -> BiffConfig:
        """Return the resolved configuration."""
        ...

    @property
    def checkout(self) -> Checkout:
        """Return the caller's repository enablement policy."""
        ...

    @property
    def repo_common_root(self) -> Path:
        """Return the root shared by linked worktrees."""
        ...

    @property
    def bound_session_id(self) -> str | None:
        """Return the session bound to the current call, if identified."""
        ...

    @property
    def emitter(self) -> ChannelEmitter:
        """Return the channel sender for this client."""
        ...


class ToolOutput(Protocol):
    """Run a command and update the client's display when it has one."""

    async def ask(self, method: str, **params: JsonValue) -> Reply:
        """Run a daemon command."""
        ...

    async def read(self, then: Action) -> Reply:
        """Read mail and invoke *then* after confirmation."""
        ...

    async def refresh(self) -> None:
        """Refresh the display if the client has one."""
        ...

    def renamed(self, name: str) -> None:
        """Record the new display name."""
        ...

    def run_later(self, work: Coroutine[object, object, None]) -> None:
        """Defer display work until after the reply."""
        ...
