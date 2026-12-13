"""Scoped repository activation and status tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from biff._stdlib import enablement_status
from biff.marker_paths import Scope

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from biff.server.state import ServerState


def register(mcp: FastMCP[ServerState], state: ServerState) -> None:
    """Register the biff enable/disable tool."""

    @mcp.tool(
        name="biff",
        description=(
            "Enable or disable biff for this repo. "
            "Use action='enable' to activate, action='disable' to deactivate."
        ),
    )
    async def biff(
        action: Literal["enable", "disable"],
        scope: Literal["project", "local"] = "local",
        *,
        refresh: bool = False,
        opt_out: bool = False,
        clear_opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> str:
        """Enable or disable Biff for the current repository.

        Local scope is the default and changes only ignored checkout files.
        Use project scope to change shared policy and manage CI and Git hooks.

        Returns:
            A change report and restart guidance. Missing repositories, unresolved
            hook directories, and permission-edit failures are reported in text.

        Raises:
            OSError: An enablement artifact cannot be read, written, or removed.
            ValueError: The bundled workflow template cannot be rendered safely.
        """
        repo_root = state.checkout.repo_root
        if repo_root is None:
            return "Error: not in a git repository."

        if action == "enable":
            if opt_out:
                return "Error: opt_out is only valid with disable."
            return state.toggle.enable(
                repo_root,
                scope=Scope(scope),
                refresh=refresh,
                clear_opt_out=clear_opt_out,
                replace_workflow=replace_workflow,
            )
        if refresh or clear_opt_out or replace_workflow:
            return "Error: refresh, clear_opt_out, and replace_workflow require enable."
        return state.toggle.disable(repo_root, scope=Scope(scope), opt_out=opt_out)

    @mcp.tool(name="status")
    async def status() -> str:
        """Report Biff's effective activation in this checkout."""
        root = state.checkout.repo_root
        return (
            enablement_status(root)
            if root
            else "Biff checkout: not in a git repository."
        )
