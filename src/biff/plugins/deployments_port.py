"""The port for the CI workflow and git hooks ``enable`` writes into a checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["CheckoutDeployments"]


class CheckoutDeployments(Protocol):
    """The CI workflow and git hooks ``enable`` writes into a checkout."""

    def hooks_dir_resolved(self, root: Path) -> bool:
        """Return whether git names a hooks directory for *root*."""
        ...

    def check_workflow_destination(self, root: Path, *, replace: bool) -> None:
        """Refuse an occupied workflow that differs from biff's render.

        Raises:
            ValueError: the workflow is occupied and *replace* is false.
        """
        ...

    def deploy_workflow(self, root: Path) -> bool:
        """Write the CI workflow.  Returns ``True`` when the file changed."""
        ...

    def deploy_hooks(self, root: Path) -> tuple[str, ...]:
        """Write the git hooks.  Returns the names that changed."""
        ...

    def remove_hooks(self, root: Path) -> tuple[str, ...]:
        """Strip biff from the git hooks.  Returns the names that changed."""
        ...

    def remove_workflow(self, root: Path) -> bool:
        """Delete biff's CI workflow.  Returns ``True`` when one was removed."""
        ...

    def missing_hooks(self, root: Path) -> tuple[str, ...]:
        """Return the git hooks biff should own but does not."""
        ...

    def workflow_current(self, root: Path) -> bool:
        """Return whether the CI workflow matches biff's render for *root*."""
        ...
