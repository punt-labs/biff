"""Write and check the CI workflow and git hooks of one checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.ci_workflow import (
    check_ci_workflow,
    check_workflow_destination,
    deploy_ci_workflow,
    remove_ci_workflow,
)
from biff.git_hooks import (
    check_git_hooks,
    deploy_git_hooks,
    remove_git_hooks,
    resolve_hooks_dir,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["GitCheckoutDeployments"]


@final
class GitCheckoutDeployments:
    """The file writes ``enable`` and ``disable`` make in a git checkout."""

    __slots__ = ()

    @staticmethod
    def hooks_dir_resolved(root: Path) -> bool:
        """Return whether git names a hooks directory for *root*."""
        return resolve_hooks_dir(root) is not None

    @staticmethod
    def check_workflow_destination(root: Path, *, replace: bool) -> None:
        """Refuse an occupied workflow that differs from biff's render.

        Raises:
            ValueError: the workflow is occupied and *replace* is false.
        """
        check_workflow_destination(root, replace=replace)

    @staticmethod
    def deploy_workflow(root: Path) -> bool:
        """Write the CI workflow.  Returns ``True`` when the file changed."""
        return deploy_ci_workflow(root)

    @staticmethod
    def deploy_hooks(root: Path) -> tuple[str, ...]:
        """Write the git hooks.  Returns the names that changed."""
        return tuple(deploy_git_hooks(root))

    @staticmethod
    def remove_hooks(root: Path) -> tuple[str, ...]:
        """Strip biff from the git hooks.  Returns the names that changed."""
        return tuple(remove_git_hooks(root))

    @staticmethod
    def remove_workflow(root: Path) -> bool:
        """Delete biff's CI workflow, even one whose triggers are stale.

        Returns ``True`` when a workflow was removed.
        """
        return check_ci_workflow(root, allow_stale_triggers=True) and (
            remove_ci_workflow(root)
        )

    @staticmethod
    def missing_hooks(root: Path) -> tuple[str, ...]:
        """Return the git hooks biff should own but does not."""
        return tuple(check_git_hooks(root))

    @staticmethod
    def workflow_current(root: Path) -> bool:
        """Return whether the CI workflow matches biff's render for *root*."""
        return check_ci_workflow(root)
