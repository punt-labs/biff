"""The port for what ``enable`` writes into a checkout and whether it is on."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

    from biff.harness.activation_journal import ActivationJournal
    from biff.harness.artifacts_port import CheckoutArtifactStore
    from biff.harness.contract import CheckResult
    from biff.wire.marker_paths import Scope
    from biff.wire.models import RelayAuth

__all__ = ["CheckoutDeployments"]


class CheckoutDeployments(Protocol):
    """The CI workflow and git hooks ``enable`` writes into a checkout.

    It also says whether biff is on there, which the markers ``enable`` and
    ``disable`` write decide, and which relay the checkout is configured for.
    """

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
        """Return the git hooks that need ``enable``: absent, or retired but present.

        A retired hook still holding biff's dispatcher is named ``"<name> (retired)"``.
        """
        ...

    def workflow_current(self, root: Path) -> bool:
        """Return whether the CI workflow matches biff's render for *root*."""
        ...

    def checkout_artifacts(self, root: Path, scope: Scope) -> CheckoutArtifactStore:
        """Return the flags, markers and guide of *scope* in *root*."""
        ...

    def activation_journal(self) -> ActivationJournal:
        """Return an empty journal for one activation's writes."""
        ...

    def resolve_relay_config(
        self, repo_root: Path | None
    ) -> tuple[str | None, RelayAuth | None, bool]:
        """Resolve the relay URL, auth and TLS handshake mode for *repo_root*.

        A ``None`` URL means the local filesystem relay; a ``None`` root uses
        zero-config defaults.

        Raises:
            SystemExit: Shared YAML is malformed or relay overrides are invalid.
        """
        ...

    def local_relay_check(self, repo_root: Path | None) -> CheckResult:
        """Check the local filesystem relay for *repo_root* is usable."""
        ...

    def config_file_check(self, repo_root: Path) -> CheckResult:
        """Check the checkout's ``config.yaml`` is readable and says what it sets."""
        ...

    def ci_workflow_check(self, repo_root: Path) -> CheckResult:
        """Check the deployed CI workflow can notify through the checkout's relay."""
        ...

    async def relay_reachable(
        self, url: str, auth: RelayAuth | None, *, tls_handshake_first: bool
    ) -> bool:
        """Return whether the NATS relay at *url* accepts a connection."""
        ...

    def gh_authenticated(self, gh: str) -> bool:
        """Return whether the GitHub CLI at the path *gh* is logged in."""
        ...

    def verify_personal_targets(self, root: Path, *targets: Path) -> None:
        """Check *targets* are untracked and ignored before personal writes.

        Raises:
            ValueError: a target is tracked, resolves outside *root*, or
                cannot be made ignored.
        """
        ...

    def marker_decision(self, root: Path) -> tuple[bool, Path]:
        """Return whether biff is on for *root* and the marker that decided it.

        Raises:
            OSError: A marker's directory cannot be searched.
        """
        ...

    def activation_status(self, root: Path) -> str:
        """Describe the effective marker and the separate shared guide.

        Raises:
            OSError: A marker's directory cannot be searched.
        """
        ...

    def project_scope_active(self, root: Path) -> bool:
        """Return whether the shared marker is what enables biff in *root*.

        Raises:
            OSError: A marker's directory cannot be searched.
        """
        ...
