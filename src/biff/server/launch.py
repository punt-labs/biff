"""Process launch configuration shared by MCP transports."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from biff.client.config_files_port import ConfigFiles
from biff.client.host_link import HostLink
from biff.client.repo_toggle_port import RepoToggle
from biff.client.unread_dir import UNREAD_DIR
from biff.server.mcp_link import McpLink
from biff.server.state import ServerState
from biff.server.state_factory import StateBlueprint
from biff.wire._stdlib import is_enabled
from biff.wire.config import ResolvedConfig
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from biff.client.status_display import StatusDisplay


@dataclass(frozen=True)
class McpLaunch:
    """Build session resources from resolved configuration."""

    _resolved: ResolvedConfig
    toggle: RepoToggle
    config_files: ConfigFiles
    display: StatusDisplay

    @staticmethod
    def link(*, user: str, cwd: str) -> McpLink:
        """Return the link that starts biffd on this host when it is down."""
        return McpLink(
            user=user, cwd=cwd, connect=HostLink.connector(RunDir.default()).connect
        )

    def state(self) -> ServerState:
        """Create initially unbound resources; biffd holds the session's presence."""
        resolved = self._resolved
        return StateBlueprint(
            resolved.config,
            self.toggle,
            self.config_files,
            self.display,
            unread_dir=UNREAD_DIR,
            markers=partial(is_enabled, resolved.repo_root),
            repo_root=resolved.repo_root,
            repo_common_root=resolved.repo_common_root,
        ).build()
