"""Enablement -- the single definition of ``enable``/``disable``.

Both front-ends route here: the ``biff enable`` / ``biff disable`` CLI verbs and
the MCP ``biff`` tool (``/biff enable`` / ``/biff disable``).  Sharing one
definition is what makes the two surfaces equivalent -- the "two equivalent ways
to one state" model (DES-052).

``enable`` fully activates the current clone in one verb (the beads ``bd setup``
model), writing five artifacts:

- ``.punt-labs/biff/enabled`` -- the **committed** policy marker ``is_enabled()``
  reads; commit it via a PR so the whole team's repo is on.
- ``.github/workflows/biff-notify.yml`` -- the **committed** CI notify workflow.
  It runs on a GitHub Actions runner, which only ever does a fresh ``git
  checkout`` and never runs ``biff install``, so it must be a tracked file.
- ``.git/hooks/`` biff dispatchers -- **per-clone, local, never committed**
  machinery.  They are resolved with ``git rev-parse`` so worktrees and
  ``core.hooksPath`` are honored, and they gate on the marker at runtime, so
  deploying them in a not-yet-enabled clone is a safe no-op until the marker
  lands (§2.11).
- ``.claude/settings.json`` permission rules for biff's MCP tools and commands
  -- the operator's opt-in, repo-level only
  (:mod:`biff.claude_code.claude_permissions`).
- ``.punt-labs/biff/CLAUDE.md`` plus the ``@.punt-labs/biff/CLAUDE.md`` import
  in the repo ``CLAUDE.md`` -- the agent guide.  ``enable`` is the sole path that
  deposits a guide (``tool-enable-disable.md`` §2.5/§2.6); ``install`` never does.

``disable`` removes the marker, hooks, CI workflow, allow rules and the import
line.  The deposited guide is left dormant (§2.9).  ``enable``/``disable`` invoke
git only read-only (``git rev-parse`` to resolve the hooks directory); they never
create commits or stage files -- the user commits the tracked marker + CI workflow via
a PR like any repo change, while the local hooks are activated per-clone (each
contributor who wants them runs ``biff enable --scope project`` once in their
clone).  Claude Code's session/tool hooks are registered globally by the
marketplace plugin and gate on the marker at runtime, so ``enable`` never has to
touch them.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Self, final

from biff.commands.enablement_plugins import CheckoutPlugins
from biff.harness.incomplete_restores import IncompleteRestores
from biff.wire.marker_paths import Scope, enabled_marker_path, scope_dir

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from biff.harness.activation_journal import ActivationJournal
    from biff.harness.artifacts_port import CheckoutArtifactStore
    from biff.harness.contract import PermissionReport, PluginRegistry
    from biff.harness.deployments_port import CheckoutDeployments


__all__ = ["DISABLED_MESSAGE", "ENABLED_MESSAGE", "EnablementChange", "RepoEnablement"]

ENABLED_MESSAGE = (
    "biff enabled. Commit .punt-labs/biff/enabled, "
    ".github/workflows/biff-notify.yml, .punt-labs/biff/CLAUDE.md, "
    ".punt-labs/biff/vendored-files, the "
    "@.punt-labs/biff/CLAUDE.md import added to CLAUDE.md, .claude/settings.json, "
    "and .gitignore, then restart Claude Code for changes to take effect."
)
DISABLED_MESSAGE = (
    "biff disabled. Commit the removal of .punt-labs/biff/enabled, "
    ".github/workflows/biff-notify.yml, the @.punt-labs/biff/CLAUDE.md import "
    "from CLAUDE.md, and biff's rules from .claude/settings.json, then restart "
    "Claude Code for changes to take effect."
)


@dataclass(frozen=True, slots=True)
class EnablementChange:
    """What an ``enable``/``disable`` run wrote or removed, for the caller to report.

    ``git_hooks_resolved`` is ``False`` when the git hooks directory could not
    be resolved (not a git repo, or ``git`` not on ``PATH``).  It disambiguates
    an *empty* ``git_hooks_changed`` -- "already current" (resolved, nothing to
    do) from "could not deploy anything" -- so ``enable`` never reports success
    while silently deploying zero hooks.  ``permissions`` reports the
    allow rules each registered tool's installer added or removed, or why not.
    """

    ci_workflow_changed: bool
    git_hooks_changed: tuple[str, ...]
    git_hooks_resolved: bool
    permissions: tuple[PermissionReport, ...] = ()
    closing: str = ""
    incomplete: IncompleteRestores = field(default_factory=IncompleteRestores)

    def tell_incomplete(self, lines: list[str]) -> list[str]:
        """Return *lines*, then the rollback-incomplete line if the run left one."""
        return [*lines, self.incomplete.summary()] if self.incomplete else lines

    @property
    def failed(self) -> bool:
        """Whether the run must be reported as a failure (non-zero exit)."""
        return any(c.error for c in self.permissions)

    def enable_report(self) -> list[str]:
        """Return the permission lines and closing line for an ``enable`` run."""
        if self.failed:
            fix = next(c.fix for c in self.permissions if c.error)
            return [
                *self._lines("added to"),
                f"biff not enabled. {fix} and rerun the same enable command.",
            ]
        return [*self._lines("added to"), self.closing or ENABLED_MESSAGE]

    def disable_report(self) -> list[str]:
        """Return the permission lines and closing line for a ``disable`` run."""
        closing = self.closing or DISABLED_MESSAGE
        if self.failed:
            fix = next(c.fix for c in self.permissions if c.error)
            settings = fix.removeprefix("Fix ")
            closing = (
                f"biff disabled, but its allow rules are still in {settings}. "
                f"{fix} and rerun the same disable command."
            )
        return [*self._lines("removed from"), closing]

    def _lines(self, verb: str) -> list[str]:
        return [line for c in self.permissions for line in c.lines(verb)]


@final
class RepoEnablement:
    """Owns the enablement artifacts for one repository.

    The single source of truth for what ``enable``/``disable`` do, so the CLI
    verbs and the MCP ``biff`` tool stay byte-for-byte equivalent.  They invoke
    git only read-only (to resolve the hooks directory) and never create
    commits -- the user commits the tracked marker + CI workflow via a PR like
    any other repo change; the local git hooks are per-clone machinery.
    """

    __slots__ = ("_deployments", "_plugins", "_root", "_scope")

    _root: Path
    _plugins: CheckoutPlugins
    _deployments: CheckoutDeployments

    _scope: Scope

    def __new__(
        cls, repo_root: Path, plugins: PluginRegistry, scope: Scope = Scope.LOCAL
    ) -> Self:
        """Create an enablement manager; *plugins* holds each tool's installer."""
        self = super().__new__(cls)
        self._root = repo_root.resolve()
        self._plugins = CheckoutPlugins(self._root, plugins, scope == Scope.LOCAL)
        self._deployments = plugins.deployments()
        self._scope = scope
        return self

    def enable(
        self,
        *,
        refresh: bool = False,
        clear_opt_out: bool = False,
        replace_workflow: bool = False,
    ) -> EnablementChange:
        """Fully activate this clone: permissions, CI workflow, git hooks, marker.

        Fails safe three ways, so a half-activated repo is never left behind:

        1. **Unresolvable hooks dir.** If the git hooks directory cannot be
           resolved (not a git repo, or ``git`` not on ``PATH``), enable writes
           *nothing* and returns ``git_hooks_resolved=False``; the caller emits
           the shared NOTICE instead of claiming success.
        2. **Write failure.** On the happy path the marker (which
           ``is_enabled`` reads) is written LAST, so any exception raised while
           deploying the CI workflow or the git hooks leaves the marker absent
           and the repo cleanly OFF. (``deploy_ci_workflow`` returning ``False``
           is a no-op "already current", not a failure -- real failures raise.)
           Every settings file the grant wrote is journaled, so the failure
           restores each one's content and mode. The empty lock file stays,
           because other processes may hold or open it. A file edited since is
           put right rule by rule; anything that cannot be restored is logged
           and returned in ``EnablementChange.incomplete``, which both the CLI
           and the MCP tool report.
        3. **Permissions refused.** Each tool's grant runs first; if one is
           refused (malformed file, symlink, home directory) the earlier
           grants are restored from the journal, nothing else is written, and
           the change reports ``failed``.
        """
        local = self._scope == Scope.LOCAL
        opt_out = scope_dir(self._root, Scope.PROJECT) / "opt-out"
        artifacts = self._deployments.checkout_artifacts(self._root, self._scope)
        self._check_enable_policy(
            artifacts,
            opt_out,
            clear_opt_out=clear_opt_out,
            replace_workflow=replace_workflow,
        )
        if local and artifacts.holds_file(enabled_marker_path(self._root)):
            return self._journaled(artifacts, partial(self._inherit_project, artifacts))
        if not local and not self._deployments.hooks_dir_resolved(self._root):
            return EnablementChange(
                ci_workflow_changed=False,
                git_hooks_changed=(),
                git_hooks_resolved=False,
            )
        if not local:
            self._deployments.check_workflow_destination(
                self._root, replace=replace_workflow
            )
        artifacts.guide.validate(refresh=refresh)
        if local:
            self._verify_personal(artifacts, enable=True)
        return self._journaled(
            artifacts,
            partial(
                self._apply_activation,
                artifacts,
                refresh=refresh,
                clear=opt_out if clear_opt_out else None,
            ),
        )

    def _journaled(
        self,
        artifacts: CheckoutArtifactStore,
        step: Callable[[ActivationJournal], EnablementChange],
    ) -> EnablementChange:
        """Run *step*, restoring what it journaled unless it succeeds."""
        writes = self._deployments.activation_journal()
        try:
            with writes.recording():
                result = step(writes)
                if not result.failed:
                    writes.pop_all()
        except BaseException as exc:
            if writes.incomplete:
                exc.add_note(writes.incomplete.summary())
            if note := artifacts.ignore_stray_locks():
                exc.add_note(note)
            raise
        # A refusal or a failed change returns instead of raising, and can leave a
        # lock file too; one step covers every outcome.
        left = writes.incomplete.plus(artifacts.ignore_stray_locks())
        return replace(result, incomplete=left)

    def _apply_activation(
        self,
        artifacts: CheckoutArtifactStore,
        writes: ActivationJournal,
        *,
        refresh: bool,
        clear: Path | None,
    ) -> EnablementChange:
        local = self._plugins.local
        claude = self._root / ".claude"
        # Every settings file a grant may write is journaled, so a later failure
        # restores each byte for byte.
        files = [claude / "settings.local.json"]
        if not local:
            files.insert(0, claude / "settings.json")
        grants, refusals = writes.apply_locked(self._plugins.grant, *files)
        if refusals:
            return EnablementChange(
                ci_workflow_changed=False,
                git_hooks_changed=(),
                git_hooks_resolved=True,
                permissions=refusals,
            )
        permissions = tuple(c for _, c in grants)
        try:
            ci_changed, hooks_changed, changes = self._deploy(
                artifacts, writes, refresh=refresh, clear=clear
            )
        except BaseException:
            # Journaled, so the revoke is undone before the grant it follows.
            writes.apply_locked(lambda: self._plugins.rollback(grants), *files)
            raise
        artifacts.report(
            "enable",
            {
                "workflow": ci_changed,
                "hooks": bool(hooks_changed),
                "permissions": any(c.touched for c in permissions),
                **changes,
            },
        )
        return EnablementChange(
            ci_workflow_changed=ci_changed,
            git_hooks_changed=hooks_changed,
            git_hooks_resolved=True,
            permissions=permissions,
            closing=(
                "biff enabled in this checkout only. "
                "Restart Claude Code to load its guide."
                if local
                else ""
            ),
        )

    def _deploy(
        self,
        artifacts: CheckoutArtifactStore,
        writes: ActivationJournal,
        *,
        refresh: bool,
        clear: Path | None,
    ) -> tuple[bool, tuple[str, ...], dict[str, bool]]:
        """Write the CI workflow, hooks and artifacts a grant is followed by.

        Returns whether the workflow changed, the hooks that changed, and what
        each artifact reported.
        """
        local = self._plugins.local
        ci_changed = False if local else self._deployments.deploy_workflow(self._root)
        hooks_changed = () if local else self._deployments.deploy_hooks(self._root)
        changes = self._enable_artifacts(artifacts, writes, refresh=refresh)
        if local:
            disabled = artifacts.disabled
            writes.apply(lambda: disabled.unlink(missing_ok=True), disabled)
        if clear is not None:
            clear.unlink(missing_ok=True)
        return ci_changed, hooks_changed, changes

    def _check_enable_policy(
        self,
        artifacts: CheckoutArtifactStore,
        opt_out: Path,
        *,
        clear_opt_out: bool,
        replace_workflow: bool,
    ) -> None:
        if self._scope == Scope.LOCAL and (clear_opt_out or replace_workflow):
            msg = (
                "--clear-opt-out (the biff tool's opt_out) and --replace-workflow"
                " require --scope project"
            )
            raise ValueError(msg)
        if artifacts.present(opt_out) and not clear_opt_out:
            msg = (
                f"Biff is opted out: {opt_out}. Use --scope project --clear-opt-out"
                " (the biff tool: scope=project, opt_out=true)."
            )
            raise ValueError(msg)

    def _inherit_project(
        self, artifacts: CheckoutArtifactStore, writes: ActivationJournal
    ) -> EnablementChange:
        """Turn this checkout on under the project's enable, granting nothing.

        The personal settings can still hold retired rules, which would prompt
        here whatever the project grants, so they are removed.
        """
        claude = self._root / ".claude"
        settings = claude / "settings.local.json"
        disabled = artifacts.disabled
        is_disabled = artifacts.present(disabled)
        self._deployments.verify_personal_targets(
            self._root,
            settings,
            claude / ".settings.local.json.punt-import.lock",
            *((disabled,) if is_disabled else ()),
        )
        permissions = writes.apply_locked(self._plugins.retire, settings)
        result = EnablementChange(
            ci_workflow_changed=False,
            git_hooks_changed=(),
            git_hooks_resolved=True,
            permissions=permissions,
            closing="biff enabled by the project.",
        )
        if not result.failed and is_disabled:
            disabled.unlink()
        return result

    def disable(self, *, opt_out: bool = False) -> EnablementChange:
        """Deactivate this clone: remove the marker, git hooks, and CI workflow.

        Removes exactly what :meth:`enable` added, permission rules included, and
        any retired rule in the same settings file.
        The marker is removed
        first, so the repo reads OFF immediately even if a later step fails, and
        the allow rules are revoked next -- before any step that can raise -- so
        a hooks or CI failure cannot strand them.  A refused revoke reports
        ``failed`` rather than success.
        Idempotent.  Proceeds even when the hooks dir is unresolvable (there is
        simply nothing local to remove); ``git_hooks_resolved`` still reports
        whether it resolved, for symmetry with :meth:`enable`.
        """
        local = self._scope == Scope.LOCAL
        if opt_out and local:
            msg = "--opt-out requires --scope project"
            raise ValueError(msg)
        artifacts = self._deployments.checkout_artifacts(self._root, self._scope)
        shared = artifacts.holds_file(enabled_marker_path(self._root))
        if local:
            self._verify_personal(artifacts, enable=False)
        resolved = local or self._deployments.hooks_dir_resolved(self._root)
        self._put_disable_flags(
            artifacts, opt_out=opt_out, over_shared=local and shared
        )
        marker_changed = artifacts.remove_marker()
        permissions = self._plugins.revoke()
        hooks_changed = () if local else self._deployments.remove_hooks(self._root)
        ci_changed = not local and self._deployments.remove_workflow(self._root)
        import_changed = self._plugins.unregister_guides()
        artifacts.report(
            "disable",
            {
                "marker": marker_changed,
                "workflow": ci_changed,
                "hooks": bool(hooks_changed),
                "permissions": any(c.touched for c in permissions),
                "guide_import": import_changed,
            },
        )
        return EnablementChange(
            ci_workflow_changed=ci_changed,
            git_hooks_changed=hooks_changed,
            git_hooks_resolved=resolved,
            permissions=permissions,
            closing=self._disabled_message(local=local, shared=shared, opt_out=opt_out),
        )

    @staticmethod
    def _put_disable_flags(
        artifacts: CheckoutArtifactStore, *, opt_out: bool, over_shared: bool
    ) -> None:
        """Write the opt-out flag, and the disabled flag over a shared enable.

        Both are written before the marker goes, so a later failure still
        leaves the checkout reading as off.
        """
        if opt_out:
            artifacts.put_flag("opt-out")
        if over_shared:
            artifacts.put_flag("disabled")

    @staticmethod
    def _disabled_message(*, local: bool, shared: bool, opt_out: bool) -> str:
        if opt_out:
            return f"{DISABLED_MESSAGE} Commit .punt-labs/biff/opt-out too."
        if local:
            suffix = " The shared guide still loads." if shared else ""
            return f"biff disabled in this checkout only.{suffix}"
        return ""

    def _verify_personal(
        self, artifacts: CheckoutArtifactStore, *, enable: bool
    ) -> None:
        directory = artifacts.directory
        base = self._root
        targets = [
            directory / "enabled",
            directory / "disabled",
            base / "CLAUDE.local.md",
            base / ".CLAUDE.local.md.punt-import.lock",
            base / ".claude/settings.local.json",
            base / ".claude/.settings.local.json.punt-import.lock",
        ]
        if enable:
            targets.extend(artifacts.guide.paths)
        self._deployments.verify_personal_targets(base, *targets)

    def _enable_artifacts(
        self,
        artifacts: CheckoutArtifactStore,
        writes: ActivationJournal,
        *,
        refresh: bool,
    ) -> dict[str, bool]:
        local = self._scope == Scope.LOCAL
        guide = artifacts.guide
        guide_paths = (
            guide.paths
            if local and (refresh or not artifacts.present(guide.paths[0]))
            else ()
        )
        host = self._root / "CLAUDE.local.md"
        imports = (host.resolve(),) if local else ()
        marker = (artifacts.directory / "enabled",) if local else ()
        return {
            "guide": writes.apply(lambda: guide.deposit(refresh=refresh), *guide_paths),
            "guide_import": writes.apply(
                self._plugins.register_guides,
                *imports,
                lock=host.with_name(f".{host.name}.punt-import.lock")
                if local
                else None,
            ),
            "ignore": not local and artifacts.ignore_locks(),
            "marker": writes.apply(artifacts.write_marker, *marker),
        }
