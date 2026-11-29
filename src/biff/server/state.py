"""Server state container for biff MCP tools.

All shared state lives in a frozen dataclass. Tool closures capture it
directly during registration; it is also available as the lifespan context.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

from fastmcp.exceptions import ToolError
from mcp.server.subscriptions import InMemorySubscriptionBus as NotificationBus

from biff._stdlib import Scope, is_enabled
from biff.models import BiffConfig
from biff.relay import Relay
from biff.relay_gate import RelayGate
from biff.server.channel_check import ChannelCheck
from biff.server.channel_emitter import ChannelEmitter
from biff.server.display_queue import DisplayQueue
from biff.server.hook_activity import HookActivity
from biff.server.wake import WakeSignal
from biff.session_routing import SessionRouting
from biff.talk_state import TalkState
from biff.tty import build_session_key

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable


async def _no_biffd() -> str:
    """Fail: the default of a server that has no biffd to ask."""
    msg = "this server has no biffd to ask"
    raise ToolError(msg)


class RepoToggle(Protocol):
    """Turn biff on or off for a repo and report what changed as text.

    ``cli`` builds the concrete toggle, so the MCP server needs no install
    code of its own.
    """

    def enable(
        self,
        root: Path,
        *,
        scope: Scope = Scope.LOCAL,
        refresh: bool = False,
        clear_opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> str:
        """Enable biff in *root* and return the report."""
        ...

    def disable(
        self, root: Path, *, scope: Scope = Scope.LOCAL, opt_out: bool = False
    ) -> str:
        """Disable biff in *root* and return the report."""
        ...


@dataclass(frozen=True)
class ServerState:
    """Immutable container for all server-wide shared state."""

    config: BiffConfig
    relay: Relay
    # Parent of ``git rev-parse --git-common-dir``: the same absolute path from
    # the main checkout and every linked worktree.  Used for cross-worktree
    # coordination (wall marker path, ``write_active_session`` third line so
    # ``_detect_collisions`` matches across linked worktrees) — the per-worktree
    # ``repo_root`` stays as-is for write-through to per-worktree files
    # (DES-054).  Required: ``StateBlueprint.build`` resolves
    # ``None`` inputs to ``repo_root`` (matching the loader's fallback), so the
    # field's runtime type is always ``Path`` and every reader is unconditional.
    repo_common_root: Path
    # What the ``biff`` enable/disable tool runs.  Required: ``cli`` builds it
    # with every tool's installer, so a state cannot skip their permissions.
    toggle: RepoToggle
    wake: WakeSignal = field(default_factory=WakeSignal)
    display_queue: DisplayQueue = field(default_factory=DisplayQueue)
    tool_events: NotificationBus = field(default_factory=NotificationBus, compare=False)
    tty: str = ""
    hostname: str = ""
    pwd: str = ""
    unread_path: Path | None = None
    owns_relay: bool = True
    # biffd holds this session's presence row, so this process registers,
    # heartbeats, reaps and releases nothing of it.
    served_by_biffd: bool = False
    # Closed until biffd accepted a hello of this process, which proves its relay
    # settings equal the seed; until then no relay of its own may dial.
    relay_gate: RelayGate = field(default_factory=RelayGate, compare=False)
    dormant: bool = False
    follow_enablement: bool = False
    repo_root: Path | None = None
    org_repos: frozenset[str] = field(default_factory=lambda: frozenset[str]())
    # ``time.monotonic()`` of the last org-repos refresh attempt (success or
    # failure). ``None`` before the first attempt. Throttles ``_refresh_org_repos``
    # so this non-critical, stale-tolerant call stops competing with user-facing
    # calls for the shared connection's wedge-detection budget.
    org_repos_refreshed_at: float | None = None
    talk: TalkState = field(init=False)
    # The doctor's pending channel check: one token, one request a minute.
    channel_check: ChannelCheck = field(default_factory=ChannelCheck)
    # Sends channel events; dormant until channel mode gives it a link (DES-087).
    emitter: ChannelEmitter = field(init=False)
    # Called with the session ``bind`` points the server at; the channel feed of
    # a client of biffd follows the session through it.
    session_bound: Callable[[SessionRouting], None] = field(
        default=lambda _routing: None, compare=False
    )
    # Asks biffd for the tty name it gave the bound session.  It raises
    # ToolError unless biffd accepted the hello, which proves this
    # process's relay settings equal the ones biffd was seeded with.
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

    @property
    def checkout_off(self) -> bool:
        """Use the current markers for real MCP processes."""
        return (
            not is_enabled(self.repo_root) if self.follow_enablement else self.dormant
        )

    def __post_init__(self) -> None:
        """Compose the shared ephemeral talk state from this server's identity.

        ``TalkState`` is mutable and held by reference inside the frozen
        state — the same seating ``WakeSignal`` and ``DisplayQueue``
        get.  The always-on talk subscription feeds it every frame and the
        state-returning tool drains it (talk_state.py, DES-020/021).  The
        display ``tty_name`` is populated after registration via
        ``TalkState.set_tty_name``.
        """
        object.__setattr__(
            self,
            "talk",
            TalkState(
                relay=self.relay,
                user=self.config.user,
                tty=self.tty,
                session_key=self.session_key,
            ),
        )
        object.__setattr__(
            self,
            "emitter",
            ChannelEmitter(self, self.wake.wake, check=self.channel_check),
        )

    @property
    def relay_open(self) -> bool:
        """Whether this process may open a relay connection of its own.

        A server whose session biffd holds must first have a hello accepted: its
        credentials go only to the relay biffd was seeded with.
        """
        return self.relay_gate.is_open

    def accept_biffd(self) -> None:
        """Record that biffd accepted a hello of this process."""
        self.relay_gate.open()

    @property
    def session_key(self) -> str:
        """Composite key ``{user}:{tty}`` for this server instance."""
        return build_session_key(self.config.user, self.tty)

    async def heartbeat(self) -> None:
        """Keep this session alive in the relay, carrying the hook's tool stamp."""
        activity = HookActivity(self.relay, self.session_key, self.unread_path)
        await activity.heartbeat()

    @property
    def is_bound(self) -> bool:
        """Whether a caller has declared the session this server serves."""
        return self.bound_session_id is not None

    def bind(self, routing: SessionRouting) -> None:
        """Point this server at the session *routing* names.

        The same session again is a no-op.  A different session_id on this
        long-lived process is the owning session changing id in place
        (``/clear``, resume), so the server re-points.  Releasing what the
        previous session registered is the caller's job: see
        ``_LiveSession.attach``, which tears it down before binding.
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
        self.talk.rebind(
            tty=routing.routing_id, session_key=routing.session_key(self.config.user)
        )
        if (
            not self.checkout_off
        ):  # a repo that has not enabled biff opens nothing in biffd
            self.session_bound(routing)

    @property
    def visible_repos(self) -> frozenset[str]:
        """All repos visible to this session: self + explicit peers + org-discovered.

        Merges ``config.visible_repos`` (repo_name + explicit peers) with
        org-discovered repos from ``NatsRelay.discover_repos_for_org()``
        (DES-034).
        """
        return self.config.visible_repos | self.org_repos
