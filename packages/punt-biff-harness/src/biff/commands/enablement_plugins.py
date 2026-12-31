"""Apply and roll back activation changes across installed tool adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from biff.harness.contract import Installer, PermissionReport, PluginRegistry

    type Grants = list[tuple[Installer, PermissionReport]]


@dataclass(frozen=True, slots=True)
class CheckoutPlugins:
    """The tool adapters and settings scope for a checkout operation."""

    root: Path
    registry: PluginRegistry
    local: bool

    def grant(self) -> tuple[Grants, tuple[PermissionReport, ...]]:
        """Preflight all adapters, then grant all or roll back on refusal."""
        installers = self.registry.installers()
        refusals = tuple(
            result
            for result in (i.preflight(self.root, local=self.local) for i in installers)
            if result.error
        )
        if refusals:
            return [], refusals
        grants: Grants = []
        for installer in installers:
            granted = installer.grant(self.root, local=self.local)
            if granted.error:
                self.rollback(grants)
                return [], (granted,)
            grants.append((installer, granted))
        return grants, ()

    def rollback(self, grants: Grants) -> None:
        """Reverse what this operation's grants did, whatever the adapter."""
        for installer, granted in grants:
            installer.rollback(self.root, granted, local=self.local)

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
