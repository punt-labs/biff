"""A plugin registry that already holds the real checkout deployments."""

from __future__ import annotations

from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.harness.contract import PluginRegistry

__all__ = ["deployed_registry"]


def deployed_registry() -> PluginRegistry:
    """Return a registry with no installers and the real CI and hook writers."""
    registry = PluginRegistry()
    registry.register_deployments(GitCheckoutDeployments())
    return registry
