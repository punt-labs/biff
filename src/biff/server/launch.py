"""Process launch configuration shared by MCP transports."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.config import ResolvedConfig, is_enabled
from biff.plugins.claude_code.statusline import UNREAD_DIR
from biff.server.state import RepoToggle, ServerState
from biff.server.state_factory import StateBlueprint

if TYPE_CHECKING:
    from biff.server.status_display import StatusDisplay


@dataclass(frozen=True)
class McpLaunch:
    """Build session resources from resolved configuration."""

    _resolved: ResolvedConfig
    toggle: RepoToggle
    display: StatusDisplay

    def state(self, *, served_by_biffd: bool = False) -> ServerState:
        """Create initially unbound resources; the lifespan establishes presence.

        With *served_by_biffd* biffd holds the session's presence, so the state
        is made for a process that registers nothing itself.
        """
        resolved = self._resolved
        return StateBlueprint(
            resolved.config,
            resolved.data_dir,
            self.toggle,
            self.display,
            unread_dir=UNREAD_DIR,
            dormant=not is_enabled(resolved.repo_root),
            served_by_biffd=served_by_biffd,
            follow_enablement=True,
            repo_root=resolved.repo_root,
            repo_common_root=resolved.repo_common_root,
        ).build()
