"""Tests for the CI workflow and git hook writer registered with the CLI."""

from __future__ import annotations

from pathlib import Path

import pytest

from biff.checkout_deployments import GitCheckoutDeployments
from biff.git_hooks import GIT_HOOKS
from biff.git_repo import git_query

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
