"""Apply activation changes across installed tool adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from biff.harness.contract import PermissionReport, PluginRegistry


@dataclass(frozen=True, slots=True)
class CheckoutPlugins:
    """The tool adapters and settings scope for a checkout operation."""

    root: Path
    registry: PluginRegistry
    local: bool

    def grant(self) -> tuple[PermissionReport, ...]:
        """Preflight all adapters, then grant each; a refusal stops the rest.

        The reports of the grants that completed come first, then the refusal.
        """
        installers = self.registry.installers()
        refusals = tuple(
            result
            for result in (i.preflight(self.root, local=self.local) for i in installers)
            if result.error
        )
        if refusals:
            return refusals
        reports: list[PermissionReport] = []
        for installer in installers:
            reports.append(installer.grant(self.root, local=self.local))
            if reports[-1].error:
                break
        return tuple(reports)

    def retire(self, prepare: Callable[[], None]) -> tuple[PermissionReport, ...]:
        """Remove every adapter's retired rules, after *prepare* if it has any."""
        return tuple(
            i.retire(self.root, prepare, local=self.local)
            for i in self.registry.installers()
        )

    def revoke(self) -> tuple[PermissionReport, ...]:
        """Revoke the rules from every adapter."""
        return tuple(
            i.revoke(self.root, local=self.local) for i in self.registry.installers()
        )

    def register_guides(self) -> bool:
        """Register every adapter's guide and report whether a host file changed."""
        return (
            sum(
                i.register_guide(self.root, local=self.local)
                for i in self.registry.installers()
            )
            > 0
        )

    def unregister_guides(self) -> bool:
        """Unregister every guide and report whether a host file changed."""
        return (
            sum(
                i.unregister_guide(self.root, local=self.local)
                for i in self.registry.installers()
            )
            > 0
        )
