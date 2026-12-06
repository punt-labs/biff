"""Process launch configuration shared by MCP transports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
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

    def state(self) -> ServerState:
        """Create initially unbound resources; biffd holds the session's presence."""
        resolved = self._resolved
        return StateBlueprint(
            resolved.config,
            self.toggle,
            self.display,
            unread_dir=UNREAD_DIR,
            dormant=not is_enabled(resolved.repo_root),
            markers=partial(is_enabled, resolved.repo_root),
            repo_root=resolved.repo_root,
            repo_common_root=resolved.repo_common_root,
        ).build()
