"""The checkout integrations available to both the daemon and the terminal."""

from __future__ import annotations

from biff.claude_code.installer import ClaudeCodeInstaller
from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.harness.contract import PluginRegistry


def plugin_registry() -> PluginRegistry:
    """Use the same settings and Git targets for CLI and MCP enablement."""
    registry = PluginRegistry()
    registry.register("claude-code", ClaudeCodeInstaller())
    registry.register_deployments(GitCheckoutDeployments())
    return registry
