"""Process launch configuration shared by MCP transports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from biff.client.host import HostConnector
from biff.config import ResolvedConfig, is_enabled
from biff.plugins.claude_code.statusline import UNREAD_DIR
from biff.run_dir import RunDir
from biff.server.mcp_link import McpLink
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

    @staticmethod
    def link(*, user: str, cwd: str) -> McpLink:
        """Return the link that starts biffd on this host when it is down."""
        return McpLink(
            user=user, cwd=cwd, connect=HostConnector(RunDir.default()).connect
        )

    def state(self) -> ServerState:
        """Create initially unbound resources; biffd holds the session's presence."""
        resolved = self._resolved
        return StateBlueprint(
            resolved.config,
            self.toggle,
            self.display,
            unread_dir=UNREAD_DIR,
            markers=partial(is_enabled, resolved.repo_root),
            repo_root=resolved.repo_root,
            repo_common_root=resolved.repo_common_root,
        ).build()
