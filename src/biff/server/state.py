"""Server state container for biff MCP tools.

All shared state lives in a frozen dataclass. Tool closures capture it
directly during registration; it is also available as the lifespan context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from fastmcp.exceptions import ToolError
from mcp.server.subscriptions import InMemorySubscriptionBus as NotificationBus

from biff.checkout import Checkout
from biff.client.display_queue import DisplayQueue
from biff.server.arrivals_snapshot import SnapshotHub
from biff.server.channel_check import ChannelCheck
from biff.server.channel_emitter import ChannelEmitter
from biff.wire.models import BiffConfig
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.client.config_files_port import ConfigFiles
    from biff.client.repo_toggle_port import RepoToggle
    from biff.client.status_display import StatusDisplay


@dataclass(frozen=True)
class ServerState:
    """Immutable container for all server-wide shared state."""

    @staticmethod
    async def _no_biffd() -> str:
        """Fail: the default of a server that has no biffd to ask."""
        msg = "this server has no biffd to ask"
        raise ToolError(msg)

    config: BiffConfig
    # Parent of ``git rev-parse --git-common-dir``: the same absolute path from
    # the main checkout and every linked worktree.  Used for cross-worktree
    # coordination (wall marker path, ``ActiveMarker`` third line so
    # ``detect_collisions`` matches across linked worktrees) — the per-worktree
    # ``repo_root`` stays as-is for write-through to per-worktree files
    # (DES-054).  Required: ``StateBlueprint.build`` resolves
    # ``None`` inputs to ``repo_root`` (matching the loader's fallback), so the
    # field's runtime type is always ``Path`` and every reader is unconditional.
    repo_common_root: Path
    # What the ``biff`` enable/disable tool runs.  Required: ``cli`` builds it
    # with every tool's installer, so a state cannot skip their permissions.
    toggle: RepoToggle
    # The repo's config files, read and written by the relay and poll tools.
    # Required for the same reason: ``cli`` builds the concrete files.
    config_files: ConfigFiles
    # Whether biff is off in this checkout, and where the checkout is.
    checkout: Checkout
    # Writes the status file and speaks walls.  Required: ``cli`` builds it with
    # the concrete writer and voice, so the server imports neither.
    display: StatusDisplay
    display_queue: DisplayQueue = field(default_factory=DisplayQueue)
    tool_events: NotificationBus = field(default_factory=NotificationBus, compare=False)
    tty: str = ""
    unread_path: Path | None = None
    # The doctor's pending channel check: one token, one request a minute.
    channel_check: ChannelCheck = field(default_factory=ChannelCheck)
    # Sends channel events (DES-087).  ``McpAssembly.feed_channel_from`` sets it,
    # once, to the emitter biffd's channel feed drives; until then it is unset.
    emitter: ChannelEmitter = field(init=False, compare=False)
    # Where the channel feed of a client of biffd offers each snapshot it takes.
    snapshots: SnapshotHub = field(default_factory=SnapshotHub, compare=False)
    # Called with the session ``bind`` points the server at; the channel feed of
    # a client of biffd follows the session through it.
    session_bound: Callable[[SessionRouting], None] = field(
        default=lambda _routing: None, compare=False
    )
    # Asks biffd for the tty name it gave the bound session.  It raises
    # ToolError when biffd refuses this process.
    biffd_tty_name: Callable[[], Awaitable[str]] = field(
        default=_no_biffd, compare=False
    )
    activation_detached: Callable[[], Awaitable[None]] | None = field(
        default=None, compare=False
    )
    # The session this server is bound to, set once by ``bind`` on the first
    # identified call.  ``None`` until then.
    bound_session_id: str | None = None
    # Directory the unread status file lives in; ``bind`` resolves the
    # per-session file name inside it once the session is known.
    unread_dir: Path | None = None

    def bind(self, routing: SessionRouting, *, off: bool) -> None:
        """Point this server at the session *routing* names.

        *off* is the caller's one reading of ``checkout.off`` for this decision:
        a second read here could disagree with the caller's.

        The same session again is a no-op.  A different session_id on this
        long-lived process is the owning session changing id in place
        (``/clear``, resume), so the server re-points.  This only re-points:
        biffd holds the previous session and what it registered, and this
        process releases nothing.
        """
        if self.bound_session_id == routing.session_id:
            return
        object.__setattr__(self, "bound_session_id", routing.session_id)
        object.__setattr__(self, "tty", routing.routing_id)
        if self.unread_dir is not None:
            object.__setattr__(
                self, "unread_path", routing.unread_path(self.unread_dir)
            )
        self.channel_check.reset()
        # a repo that has not enabled biff opens nothing in biffd
        if not off:
            self.session_bound(routing)
