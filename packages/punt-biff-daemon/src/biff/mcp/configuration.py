"""Use the MCP configuration operations without creating a server or a client."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from biff.mcp.tools.biff_relay import RelayTool
from biff.mcp.tools.poll_config import PollTool

if TYPE_CHECKING:
    from pathlib import Path

    from biff.client.config_files_port import ConfigFiles


@dataclass(frozen=True, slots=True)
class CheckoutConfig:
    """Read and update the settings in one checkout through its config files."""

    files: ConfigFiles
    root: Path

    def relay(self, url: str, auth: str, relay_type: str, *, local: bool) -> str:
        """Replace a relay in the selected configuration layer."""
        return RelayTool(self.files, self.root).configure(
            url, auth, relay_type, local=local
        )

    def set_poll_interval(self, unread: Path, interval: str) -> str:
        """Update the interval and the nudge flag for this session."""
        return PollTool(self.files, self.root).configure(unread, interval)

    def poll_interval(self, default: float) -> float:
        """Read the current local override, falling back to the resolved cadence."""
        value = self.files.personal(self.root).get("poll_interval")
        if isinstance(value, int | float) and value >= 0:
            return float(value)
        return default
