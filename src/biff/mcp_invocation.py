"""The options, usage pipeline and repo toggle the root CLI hands to the MCP entry."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from biff.config_files_port import ConfigFiles
    from biff.repo_toggle_port import RepoToggle
    from biff.status_display import StatusDisplay
    from biff.usage import UsageCapture

__all__ = ["McpInvocation"]


@dataclass(frozen=True, slots=True)
class McpInvocation:
    """Options, usage pipeline and repo toggle owned by the root CLI context."""

    user: str | None
    usage: UsageCapture
    toggle: RepoToggle
    config_files: ConfigFiles
    display: StatusDisplay
