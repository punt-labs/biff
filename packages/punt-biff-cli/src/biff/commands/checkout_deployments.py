"""Write and check the CI workflow, git hooks and activation of one checkout."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from biff.commands.ci_workflow import (
    check_ci_workflow,
    check_workflow_destination,
    deploy_ci_workflow,
    remove_ci_workflow,
)
from biff.commands.enablement_artifacts import CheckoutArtifacts
from biff.commands.gh_cli import GhCli
from biff.commands.git_hooks import (
    check_git_hooks,
    deploy_git_hooks,
    remove_git_hooks,
    resolve_hooks_dir,
)
from biff.commands.personal_targets import PersonalTargets
from biff.commands.relay_check import LocalRelayCheck
from biff.commands.relay_reach import RelayReach
from biff.harness.rollback import ActivationWrites
from biff.wire._stdlib import effective_marker, enablement_status
from biff.wire.config import resolve_relay_config

if TYPE_CHECKING:
    from pathlib import Path

    from biff.harness.contract import CheckResult
    from biff.wire.marker_paths import Scope
    from biff.wire.models import RelayAuth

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
    def checkout_artifacts(root: Path, scope: Scope) -> CheckoutArtifacts:
        """Return the flags, markers and guide of *scope* in *root*."""
        return CheckoutArtifacts(root, scope)

    @staticmethod
    def activation_journal() -> ActivationWrites:
        """Return an empty journal for one activation's writes."""
        return ActivationWrites()

    @staticmethod
    def resolve_relay_config(
        repo_root: Path | None,
    ) -> tuple[str | None, RelayAuth | None, bool]:
        """Resolve the relay URL, auth and TLS handshake mode for *repo_root*.

        A ``None`` URL means the local filesystem relay; a ``None`` root uses
        zero-config defaults.

        Raises:
            SystemExit: Shared YAML is malformed or relay overrides are invalid.
        """
        return resolve_relay_config(repo_root)

    @staticmethod
    def local_relay_check(repo_root: Path | None) -> CheckResult:
        """Check the local filesystem relay for *repo_root* is usable."""
        return LocalRelayCheck.of(repo_root)

    @staticmethod
    def config_file_check(repo_root: Path) -> CheckResult:
        """Check the checkout's ``config.yaml`` is readable and says what it sets."""
        return LocalRelayCheck.config_file(repo_root)

    @staticmethod
    def ci_workflow_check(repo_root: Path) -> CheckResult:
        """Check the deployed CI workflow can notify through the checkout's relay."""
        return LocalRelayCheck.ci_workflow(repo_root)

    @staticmethod
    async def relay_reachable(
        url: str, auth: RelayAuth | None, *, tls_handshake_first: bool
    ) -> bool:
        """Return whether the NATS relay at *url* accepts a connection."""
        return await RelayReach(
            url, auth, tls_handshake_first=tls_handshake_first
        ).connects()

    @staticmethod
    def gh_authenticated(gh: str) -> bool:
        """Return whether the GitHub CLI at the path *gh* is logged in."""
        return GhCli(gh).is_authenticated()

    @staticmethod
    def verify_personal_targets(root: Path, *targets: Path) -> None:
        """Check *targets* are untracked and ignored before personal writes.

        Raises:
            ValueError: a target is tracked, resolves outside *root*, or
                cannot be made ignored.
        """
        PersonalTargets(root).verify(*targets)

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
        """Return the git hooks that need ``enable``: absent, or retired but present."""
        return tuple(check_git_hooks(root))

    @staticmethod
    def workflow_current(root: Path) -> bool:
        """Return whether the CI workflow matches biff's render for *root*."""
        return check_ci_workflow(root)

    @staticmethod
    def marker_decision(root: Path) -> tuple[bool, Path]:
        """Return whether biff is on for *root* and the marker that decided it."""
        return effective_marker(root)

    @staticmethod
    def activation_status(root: Path) -> str:
        """Describe the effective marker and the separate shared guide."""
        return enablement_status(root)

    @staticmethod
    def project_scope_active(root: Path) -> bool:
        """Return whether the shared marker is what enables biff in *root*."""
        return CheckoutArtifacts.project_scope_active(root)
