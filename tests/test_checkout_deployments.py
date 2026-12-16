"""Tests for the CI workflow and git hook writer registered with the CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.commands.checkout_deployments import GitCheckoutDeployments
from biff.commands.git_hooks import GIT_HOOKS
from biff.wire.git_repo import git_query
from biff.wire.marker_paths import Scope, scope_dir

_WORKFLOW = Path(".github") / "workflows" / "biff-notify.yml"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    assert git_query(tmp_path, "init", "-q").returncode == 0
    return tmp_path


class TestGitCheckoutDeployments:
    def test_hooks_dir_resolves_in_a_repo(self, repo: Path) -> None:
        assert GitCheckoutDeployments.hooks_dir_resolved(repo)

    def test_hooks_dir_does_not_resolve_outside_a_repo(self, tmp_path: Path) -> None:
        assert not GitCheckoutDeployments.hooks_dir_resolved(tmp_path)

    def test_deploy_hooks_names_each_new_hook_once(self, repo: Path) -> None:
        deployments = GitCheckoutDeployments()
        assert set(deployments.deploy_hooks(repo)) == set(GIT_HOOKS)
        assert deployments.deploy_hooks(repo) == ()

    def test_missing_hooks_empties_after_deploy_and_refills_after_remove(
        self, repo: Path
    ) -> None:
        deployments = GitCheckoutDeployments()
        assert set(deployments.missing_hooks(repo)) == set(GIT_HOOKS)
        deployments.deploy_hooks(repo)
        assert deployments.missing_hooks(repo) == ()
        assert set(deployments.remove_hooks(repo)) == set(GIT_HOOKS)
        assert set(deployments.missing_hooks(repo)) == set(GIT_HOOKS)

    def test_workflow_deploys_checks_and_removes(self, repo: Path) -> None:
        deployments = GitCheckoutDeployments()
        assert not deployments.workflow_current(repo)
        assert deployments.deploy_workflow(repo)
        assert deployments.workflow_current(repo)
        assert not deployments.deploy_workflow(repo)
        assert deployments.remove_workflow(repo)
        assert not (repo / _WORKFLOW).exists()

    def test_a_tracked_personal_target_is_refused(self, repo: Path) -> None:
        target = repo / "CLAUDE.local.md"
        target.write_text("x\n")
        assert git_query(repo, "add", "-f", "CLAUDE.local.md").returncode == 0
        with pytest.raises(ValueError, match="Personal target is tracked"):
            GitCheckoutDeployments().verify_personal_targets(repo, target)

    def test_an_untracked_personal_target_is_ignored_after_verifying(
        self, repo: Path
    ) -> None:
        target = repo / "CLAUDE.local.md"
        GitCheckoutDeployments().verify_personal_targets(repo, target)
        assert git_query(repo, "check-ignore", "-q", "CLAUDE.local.md").returncode == 0

    def test_artifacts_belong_to_the_scope_they_are_asked_for(self, repo: Path) -> None:
        artifacts = GitCheckoutDeployments().checkout_artifacts(repo, Scope.LOCAL)
        assert artifacts.directory == scope_dir(repo, Scope.LOCAL)
        assert artifacts.disabled == artifacts.directory / "disabled"

    def test_artifacts_write_and_remove_the_local_marker(self, repo: Path) -> None:
        artifacts = GitCheckoutDeployments().checkout_artifacts(repo, Scope.LOCAL)
        marker = artifacts.directory / "enabled"
        assert artifacts.write_marker()
        assert artifacts.present(marker)
        assert artifacts.remove_marker()
        assert not artifacts.present(marker)

    def test_a_failed_activation_journal_undoes_its_writes(self, repo: Path) -> None:
        target = repo / "note.txt"
        target.write_text("one")
        journal = GitCheckoutDeployments().activation_journal()
        with pytest.raises(RuntimeError, match="stop"), journal.recording():
            journal.apply(lambda: target.write_text("two"), target)
            msg = "stop"
            raise RuntimeError(msg)
        assert target.read_text() == "one"
        assert not journal.incomplete

    def test_remove_workflow_leaves_a_foreign_file(self, repo: Path) -> None:
        target = repo / _WORKFLOW
        target.parent.mkdir(parents=True)
        target.write_text("name: other\n")
        assert not GitCheckoutDeployments().remove_workflow(repo)
        assert target.read_text() == "name: other\n"

    def test_occupied_destination_is_refused_unless_replaced(self, repo: Path) -> None:
        target = repo / _WORKFLOW
        target.parent.mkdir(parents=True)
        target.write_text("name: other\n")
        deployments = GitCheckoutDeployments()
        with pytest.raises(ValueError, match="--replace-workflow"):
            deployments.check_workflow_destination(repo, replace=False)
        deployments.check_workflow_destination(repo, replace=True)


class TestActivation:
    @pytest.fixture(autouse=True)
    def _biff_installed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr("biff.wire._stdlib.biff_on_path", lambda: True)

    def test_a_checkout_with_no_marker_is_off(self, tmp_path: Path) -> None:
        shared = tmp_path / ".punt-labs" / "biff" / "enabled"

        assert GitCheckoutDeployments.marker_decision(tmp_path) == (False, shared)
        assert GitCheckoutDeployments.activation_status(tmp_path).startswith(
            "Biff checkout: off"
        )
        assert not GitCheckoutDeployments.project_scope_active(tmp_path)

    def test_the_shared_marker_turns_it_on_for_the_project_scope(
        self, tmp_path: Path
    ) -> None:
        shared = tmp_path / ".punt-labs" / "biff" / "enabled"
        shared.parent.mkdir(parents=True)
        shared.write_text("")

        assert GitCheckoutDeployments.marker_decision(tmp_path) == (True, shared)
        assert GitCheckoutDeployments.activation_status(tmp_path).startswith(
            "Biff checkout: enabled"
        )
        assert GitCheckoutDeployments.project_scope_active(tmp_path)

    def test_the_local_marker_is_not_the_project_scope(self, tmp_path: Path) -> None:
        local = tmp_path / ".punt-labs" / "local" / "biff" / "enabled"
        local.parent.mkdir(parents=True)
        local.write_text("")

        assert GitCheckoutDeployments.marker_decision(tmp_path) == (True, local)
        assert not GitCheckoutDeployments.project_scope_active(tmp_path)
