"""Tests for enablement (``RepoEnablement``).

``RepoEnablement`` is the single definition of what ``enable``/``disable`` do,
so both front-ends (the CLI verbs and the MCP ``biff`` tool) produce an
identical fully-active clone (DES-052).  ``enable`` writes three
artifacts -- the committed marker, the committed CI workflow, and this clone's
local ``.git/hooks`` dispatchers -- and ``disable`` removes exactly those.

A real ``git init`` is used so ``git_hooks.resolve_hooks_dir`` (which asks
``git rev-parse``) sees a genuine repository; the suite-wide
``_confine_git_walk`` fixture (conftest) keeps the resolver from climbing into
the enclosing project repo.
"""

from __future__ import annotations

import errno
import fcntl
import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from biff.claude_code.claude_permissions import BIFF_RULES
from biff.cli.runtime import CliInvocation
from biff.commands import checkout_deployments
from biff.commands.enablement import RepoEnablement
from biff.commands.git_hooks import GIT_HOOKS, resolve_hooks_dir
from biff.commands.personal_targets import IGNORE_RULES
from biff.wire._stdlib import effective_marker
from biff.wire.marker_paths import Scope

if TYPE_CHECKING:
    from pathlib import Path


# unlink() on a directory fails with EISDIR on Linux and EPERM on macOS.
_UNLINK_DIRECTORY_ERRNOS = (errno.EISDIR, errno.EPERM)


def _make_repo(root: Path) -> Path:
    """Initialise a real git repo at *root* (needed by the hooks resolver)."""
    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "init", "-q"],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return root


def _hooks_dir(root: Path) -> Path:
    resolved = resolve_hooks_dir(root)
    assert resolved is not None
    return resolved


def _write_workflow(root: Path, filename: str, name: str) -> None:
    """Write a sibling workflow with a top-level ``name:`` field."""
    wf = root / ".github" / "workflows"
    wf.mkdir(parents=True, exist_ok=True)
    job = "on: [push]\njobs:\n  x:\n    runs-on: ubuntu-latest\n    steps: []\n"
    (wf / filename).write_text(f"name: {name}\n{job}")


def _notify_text(root: Path) -> str:
    return (root / ".github" / "workflows" / "biff-notify.yml").read_text()


class TestEnable:
    def test_writes_marker(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert (tmp_path / ".punt-labs" / "biff" / "enabled").is_file()

    def test_writes_ci_workflow(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert (tmp_path / ".github" / "workflows" / "biff-notify.yml").is_file()

    def test_deploys_git_hooks(self, tmp_path: Path) -> None:
        """Enable fully activates the clone: the local git hooks land too."""
        _make_repo(tmp_path)
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert set(change.git_hooks_changed) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            assert (_hooks_dir(tmp_path) / name).is_file()

    def test_idempotent(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert (tmp_path / ".punt-labs" / "biff" / "enabled").is_file()
        assert (tmp_path / ".github" / "workflows" / "biff-notify.yml").is_file()
        for name in GIT_HOOKS:
            assert (_hooks_dir(tmp_path) / name).is_file()

    def test_reports_changes(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        first = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert first.ci_workflow_changed is True
        assert set(first.git_hooks_changed) == set(GIT_HOOKS)
        second = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert second.ci_workflow_changed is False  # already up to date
        assert second.git_hooks_changed == ()  # hooks already deployed

    def test_ci_failure_leaves_repo_disabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed CI-workflow write must not leave the marker behind.

        The marker is written last, so if deploying the CI workflow raises,
        ``is_enabled`` still reads absent and the repo stays OFF (fail-safe)
        rather than half-enabled.
        """
        _make_repo(tmp_path)

        def boom(_root: Path) -> bool:
            raise OSError("disk full")

        monkeypatch.setattr(
            "biff.commands.checkout_deployments.deploy_ci_workflow", boom
        )

        with pytest.raises(OSError, match="disk full"):
            RepoEnablement(
                tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
            ).enable()

        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()

    def test_hook_failure_leaves_repo_disabled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A failed git-hook deploy must not leave the marker behind either."""
        _make_repo(tmp_path)

        def boom(_root: Path) -> list[str]:
            raise OSError("hooks unwritable")

        monkeypatch.setattr("biff.commands.checkout_deployments.deploy_git_hooks", boom)

        with pytest.raises(OSError, match="hooks unwritable"):
            RepoEnablement(
                tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
            ).enable()

        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()

    def test_unresolvable_hooks_writes_nothing(self, tmp_path: Path) -> None:
        """When the hooks dir can't be resolved, enable is a no-op — no marker.

        ``tmp_path`` is NOT a git repo (and the conftest git-ceiling stops the
        walk into the real repo), so ``resolve_hooks_dir`` returns ``None``.
        Enable must write nothing and report ``git_hooks_resolved=False`` rather
        than silently succeeding with zero hooks deployed.
        """
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        assert change.git_hooks_resolved is False
        assert change.git_hooks_changed == ()
        assert change.ci_workflow_changed is False
        # Nothing written: neither the marker, the CI workflow, nor hooks.
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()
        assert not (tmp_path / ".github" / "workflows" / "biff-notify.yml").exists()


class TestDisable:
    def test_removes_marker(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()

    def test_removes_ci_workflow(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert not (tmp_path / ".github" / "workflows" / "biff-notify.yml").exists()

    def test_removes_owned_workflow_after_watched_names_change(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        toggle = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.PROJECT)
        toggle.enable()
        workflows = repo / ".github/workflows"
        (workflows / "added.yml").write_text("name: Added\non: push\n")
        assert toggle.disable().ci_workflow_changed
        assert not (workflows / "biff-notify.yml").exists()

    def test_removes_git_hooks(self, tmp_path: Path) -> None:
        """Disable removes exactly what enable added, including the git hooks."""
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert set(change.git_hooks_changed) == set(GIT_HOOKS)
        for name in GIT_HOOKS:
            assert not (_hooks_dir(tmp_path) / name).exists()

    def test_idempotent(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()


class TestCiWorkflowParameterization:
    """Enable deposits a notify workflow watching THIS repo's own workflows.

    ``workflow_run`` matches a workflow's ``name:`` field, so the deposited list
    must name the enabling repo's own workflows, not biff's.
    """

    def test_watches_repo_workflow_names(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        _write_workflow(tmp_path, "build.yml", "Build")
        _write_workflow(tmp_path, "docs.yml", "Docs")
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert 'workflows: ["Build", "Docs"]' in _notify_text(tmp_path)

    def test_empty_list_when_no_sibling_workflows(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        text = _notify_text(tmp_path)
        assert "workflows: []" in text
        assert "No sibling workflows" in text

    def test_preserves_unowned_workflow(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        _write_workflow(tmp_path, "biff-notify.yml", "My notifications")
        original = _notify_text(tmp_path)
        toggle = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        )
        with pytest.raises(ValueError, match=r"biff-notify\.yml"):
            toggle.enable()
        assert not (tmp_path / ".punt-labs").exists()
        toggle.disable(opt_out=True)
        assert _notify_text(tmp_path) == original

    def test_reenable_requires_override_after_name_change(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        _write_workflow(tmp_path, "ci.yml", "Tests")
        first = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert first.ci_workflow_changed is True
        assert 'workflows: ["Tests"]' in _notify_text(tmp_path)

        _write_workflow(tmp_path, "ci.yml", "Unit Tests")  # rename the workflow
        toggle = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        )
        with pytest.raises(ValueError, match="--replace-workflow"):
            toggle.enable()
        assert 'workflows: ["Tests"]' in _notify_text(tmp_path)
        second = toggle.enable(replace_workflow=True)
        assert second.ci_workflow_changed is True  # re-rendered, not a no-op
        assert 'workflows: ["Unit Tests"]' in _notify_text(tmp_path)


class TestSurfaceEquivalence:
    """CLI ``enable`` and MCP ``enable`` leave the SAME fully-active state."""

    def test_enable_state_is_identical(self, tmp_path: Path) -> None:
        cli_repo = _make_repo(tmp_path / "cli")
        mcp_repo = _make_repo(tmp_path / "mcp")

        # Both surfaces call the same RepoEnablement definition.
        RepoEnablement(
            cli_repo, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        RepoEnablement(
            mcp_repo, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        def state(root: Path) -> tuple[bool, bool, frozenset[str]]:
            marker = (root / ".punt-labs" / "biff" / "enabled").is_file()
            ci = (root / ".github" / "workflows" / "biff-notify.yml").is_file()
            hooks = frozenset(
                name for name in GIT_HOOKS if (_hooks_dir(root) / name).is_file()
            )
            return marker, ci, hooks

        assert state(cli_repo) == state(mcp_repo)
        assert state(cli_repo) == (True, True, frozenset(GIT_HOOKS))


class TestPermissions:
    def test_enable_grants_repo_level_rules(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert change.permissions[0].changed == (
            *BIFF_RULES["allow"],
            *BIFF_RULES["ask"],
        )
        settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
        assert settings["permissions"]["allow"] == sorted(BIFF_RULES["allow"])
        assert settings["permissions"]["ask"] == sorted(BIFF_RULES["ask"])

    def test_disable_revokes_exactly_those_rules(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert change.permissions[0].changed == (
            *BIFF_RULES["allow"],
            *BIFF_RULES["ask"],
        )
        settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
        assert settings["permissions"] == {"allow": [], "ask": []}

    def test_unresolvable_hooks_grants_nothing(self, tmp_path: Path) -> None:
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert change.permissions == ()
        assert not (tmp_path / ".claude").exists()

    def test_refused_grant_writes_nothing_and_fails(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_text("{not json")
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert change.failed
        assert "biff not enabled" in change.enable_report()[-1]
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()
        assert not (tmp_path / ".github").exists()
        assert not (tmp_path / "CLAUDE.md").exists()

    def test_unclosed_fence_refuses_before_granting(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        (tmp_path / "CLAUDE.md").write_text("```text\nnever closed\n")
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert change.failed
        assert "unclosed code fence" in change.permissions[0].error
        assert "Close the code fence in CLAUDE.md" in change.enable_report()[-1]
        assert not (tmp_path / ".claude").exists()
        assert not (tmp_path / ".punt-labs" / "biff" / "enabled").exists()
        assert (tmp_path / "CLAUDE.md").read_text() == "```text\nnever closed\n"

    def test_later_failure_keeps_granted_rules(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_repo(tmp_path)
        settings = tmp_path / ".claude" / "settings.json"
        settings.parent.mkdir()
        settings.write_text(
            json.dumps({"permissions": {"allow": ["Skill(biff:plan)"]}})
        )

        def boom(_root: Path) -> None:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(
            "biff.commands.enablement_artifacts.write_enabled_marker", boom
        )
        with pytest.raises(OSError, match="No space"):
            RepoEnablement(
                tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
            ).enable()
        allow = json.loads(settings.read_text())["permissions"]["allow"]
        assert "Skill(biff:plan)" in allow
        assert "Bash(biff:*)" in allow

    def test_disable_revokes_even_when_hook_removal_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        def boom(_root: Path) -> list[str]:
            raise OSError(13, "Permission denied")

        monkeypatch.setattr(checkout_deployments, "remove_git_hooks", boom)
        with pytest.raises(OSError, match="Permission denied"):
            RepoEnablement(
                tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
            ).disable()
        settings = json.loads((tmp_path / ".claude" / "settings.json").read_text())
        assert settings["permissions"]["allow"] == []

    def test_refused_revoke_reports_failure(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        (tmp_path / ".claude" / "settings.json").write_text("[]")
        change = RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()
        assert change.failed
        assert "still in .claude/settings.json" in change.disable_report()[-1]

    def test_enable_ignores_punt_locks_once(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        (tmp_path / ".gitignore").write_text("dist/")
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert (tmp_path / ".gitignore").read_text().splitlines() == [
            "dist/",
            *IGNORE_RULES,
        ]

    def test_enable_skips_symlinked_gitignore(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        outside = tmp_path.parent / f"{tmp_path.name}-ignore"
        outside.write_text("keep\n")
        (tmp_path / ".gitignore").symlink_to(outside)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        assert outside.read_text() == "keep\n"


_REPO_IMPORT = "@.punt-labs/biff/CLAUDE.md"


class TestCheckoutScope:
    def test_settings_changed_before_grant_lock_are_kept_by_the_grant(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        repo = _make_repo(tmp_path)
        settings = repo / ".claude/settings.local.json"
        settings.parent.mkdir()
        settings.write_text("{}\n")
        blocked = repo / ".punt-labs/local/biff/disabled"
        blocked.mkdir(parents=True)
        lock_file = settings.with_name(f".{settings.name}.punt-import.lock")
        edited = '{"unrelated":true}\n'
        real_flock = fcntl.flock

        with lock_file.open("a") as other_writer:
            real_flock(other_writer, fcntl.LOCK_EX)

            def finish_other_write(fd: int, operation: int) -> None:
                if not other_writer.closed:
                    settings.write_text(edited)
                    other_writer.close()
                real_flock(fd, operation)

            monkeypatch.setattr(fcntl, "flock", finish_other_write)
            with pytest.raises(OSError, match=r"Errno") as refused:
                RepoEnablement(
                    repo, CliInvocation.plugin_registry(), Scope.LOCAL
                ).enable()
            assert refused.value.errno in _UNLINK_DIRECTORY_ERRNOS

        kept = json.loads(settings.read_text())
        assert kept["unrelated"] is True
        assert "Bash(biff:*)" in kept["permissions"]["allow"]

    @pytest.mark.parametrize("existing", [False, True])
    def test_local_enable_stops_at_the_failed_step_and_writes_no_marker(
        self, tmp_path: Path, *, existing: bool
    ) -> None:
        repo = _make_repo(tmp_path)
        local = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.LOCAL)
        directory = repo / ".punt-labs/local/biff"
        directory.mkdir(parents=True)
        blocked = directory / "disabled"
        blocked.mkdir()
        settings = repo / ".claude/settings.local.json"
        host = repo / "CLAUDE.local.md"
        guide = directory / "CLAUDE.md"
        inventory = directory / "vendored-files"
        previous = {
            settings: b'{"permissions":{"ask":["Bash(biff -*)","Bash(other)"]}}\n',
            host: b"# My personal notes\r\n",
            guide: b"# Old guide\n",
            inventory: b"CLAUDE.md\n",
        }
        if existing:
            settings.parent.mkdir()
            for path, data in previous.items():
                path.write_bytes(data)

        with pytest.raises(OSError, match=r"Errno") as refused:
            local.enable(refresh=existing)
        assert refused.value.errno in _UNLINK_DIRECTORY_ERRNOS

        assert blocked.is_dir()
        assert not (directory / "enabled").exists()
        assert "Bash(biff:*)" in settings.read_text()
        for path, data in previous.items():
            if path == settings:
                continue
            if existing:
                assert path.read_bytes() == data
            else:
                assert not path.exists()

    def test_personal_git_timeout_reports_operation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def timed_out(_root: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
            raise subprocess.TimeoutExpired(args, timeout=5)

        repo = _make_repo(tmp_path)
        monkeypatch.setattr("biff.commands.personal_targets.git_query", timed_out)
        local = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.LOCAL)
        with pytest.raises(ValueError, match="Git ls-files timed out"):
            local.enable()
        assert not (repo / ".punt-labs").exists()

    def test_local_uses_git_excludes_and_no_shared_artifacts(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        local = RepoEnablement(repo, CliInvocation.plugin_registry())
        marker = repo / ".punt-labs/local/biff/enabled"
        guide = marker.with_name("CLAUDE.md")

        assert not local.enable().failed
        assert effective_marker(repo) == (True, marker)
        assert (
            "@.punt-labs/local/biff/CLAUDE.md" in (repo / "CLAUDE.local.md").read_text()
        )
        assert (repo / ".claude/settings.local.json").is_file()
        assert not (repo / ".gitignore").exists()
        assert not (repo / ".github").exists()
        assert not (repo / ".claude/settings.json").exists()
        assert all(not (_hooks_dir(repo) / name).exists() for name in GIT_HOOKS)
        exclude = repo / ".git/info/exclude"
        assert all(rule in exclude.read_text().splitlines() for rule in IGNORE_RULES)

        assert not local.disable().failed
        assert not marker.exists()
        assert guide.is_file()
        assert not effective_marker(repo)[0]

    def test_shared_policy_and_local_override(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        plugins = CliInvocation.plugin_registry()
        shared = RepoEnablement(repo, plugins, Scope.PROJECT)
        local = RepoEnablement(repo, plugins, Scope.LOCAL)
        shared.enable()
        assert "shared guide still loads" in local.disable().disable_report()[-1]
        disabled = repo / ".punt-labs/local/biff/disabled"
        assert effective_marker(repo) == (False, disabled)
        assert _REPO_IMPORT in (repo / "CLAUDE.md").read_text()
        assert (repo / ".claude/settings.json").is_file()
        assert not local.enable().failed
        assert not disabled.exists()
        assert not (repo / "CLAUDE.local.md").exists()

        shared.disable(opt_out=True)
        opt_out = repo / ".punt-labs/biff/opt-out"
        assert effective_marker(repo) == (False, opt_out)
        with pytest.raises(ValueError, match="opt-out"):
            local.enable()
        assert not (repo / ".punt-labs/local/biff/enabled").exists()
        shared.enable(clear_opt_out=True)
        assert not opt_out.exists()
        assert effective_marker(repo)[0]


class TestRepoGuide:
    """``enable`` is the sole guide path (tool-enable-disable.md §2.5/§2.6)."""

    def test_enable_deposits_guide_and_registers_import(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)

        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        guide = tmp_path / ".punt-labs" / "biff" / "CLAUDE.md"
        assert "Biff (team messaging)" in guide.read_text()
        assert "Devin" in guide.read_text()
        assert "does not start a turn" in guide.read_text()
        assert "deserves a reply" not in guide.read_text()
        assert "permission" not in guide.read_text()
        assert "Do not automatically acknowledge" not in guide.read_text()
        host = (tmp_path / "CLAUDE.md").read_text()
        assert host.rstrip("\n").endswith(_REPO_IMPORT)

    def test_enable_is_idempotent(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()
        guide = tmp_path / ".punt-labs" / "biff" / "CLAUDE.md"
        first = guide.read_bytes()

        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        assert guide.read_bytes() == first
        assert (tmp_path / "CLAUDE.md").read_text().count(_REPO_IMPORT) == 1

    def test_local_refresh_preserves_guide_without_inventory(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        guide = repo / ".punt-labs/local/biff/CLAUDE.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("personal guide\n")
        toggle = RepoEnablement(repo, CliInvocation.plugin_registry())
        toggle.enable()
        with pytest.raises(ValueError, match="Vendored ownership conflict"):
            toggle.enable(refresh=True)
        assert guide.read_text() == "personal guide\n"
        assert not guide.with_name("vendored-files").exists()

    def test_refresh_checks_inventory_before_rewriting(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        toggle = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.PROJECT)
        toggle.enable()
        guide = repo / ".punt-labs/biff/CLAUDE.md"
        original = guide.read_bytes()
        guide.write_text("older guide\n")
        toggle.enable()
        assert guide.read_text() == "older guide\n"
        toggle.enable(refresh=True)
        assert guide.read_bytes() == original
        guide.write_text("user guide\n")
        guide.with_name("vendored-files").write_text("")
        with pytest.raises(ValueError, match="Vendored ownership conflict"):
            toggle.enable(refresh=True)
        assert guide.read_text() == "user guide\n"

    def test_enable_preserves_existing_repo_prose(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        (tmp_path / "CLAUDE.md").write_text("# Repo rules\n\nUse uv.\n")

        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        text = (tmp_path / "CLAUDE.md").read_text()
        assert text.startswith("# Repo rules\n\nUse uv.\n")
        assert text.rstrip("\n").endswith(_REPO_IMPORT)

    def test_disable_removes_import_and_leaves_guide(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).disable()

        assert _REPO_IMPORT not in (tmp_path / "CLAUDE.md").read_text()
        # Dormant: the deposited guide survives disable (§2.9).
        assert (tmp_path / ".punt-labs" / "biff" / "CLAUDE.md").is_file()

    def test_unresolvable_hooks_dir_writes_no_guide(self, tmp_path: Path) -> None:
        # Not a git repo: enable writes nothing, guide included.
        RepoEnablement(
            tmp_path, CliInvocation.plugin_registry(), Scope.PROJECT
        ).enable()

        assert not (tmp_path / ".punt-labs" / "biff" / "CLAUDE.md").exists()
        assert not (tmp_path / "CLAUDE.md").exists()


_RETIRED = (
    "Bash(biff enable)",
    "Bash(biff enable:*)",
    "Bash(biff disable)",
    "Bash(biff disable:*)",
)
_UNRELATED = "Bash(ls:*)"
_SHARED = "settings.json"
_PERSONAL = "settings.local.json"


def _seed_old_rules(root: Path, name: str) -> Path:
    path = root / ".claude" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"permissions": {"ask": [_UNRELATED, *_RETIRED]}}))
    return path


def _asks_in(path: Path) -> set[str]:
    return set(json.loads(path.read_text())["permissions"]["ask"])


def _enablement(root: Path, scope: Scope) -> RepoEnablement:
    return RepoEnablement(root, CliInvocation.plugin_registry(), scope)


class TestRetiredAskRules:
    @pytest.mark.parametrize(
        ("scope", "own", "other"),
        [(Scope.PROJECT, _SHARED, _PERSONAL), (Scope.LOCAL, _PERSONAL, _SHARED)],
    )
    @pytest.mark.parametrize("verb", ["enable", "disable"])
    def test_removed_from_its_own_scope_only(
        self, tmp_path: Path, scope: Scope, own: str, other: str, verb: str
    ) -> None:
        _make_repo(tmp_path)
        mine = _seed_old_rules(tmp_path, own)
        theirs = _seed_old_rules(tmp_path, other)
        before = theirs.read_bytes()
        enablement = _enablement(tmp_path, scope)
        enablement.enable() if verb == "enable" else enablement.disable()
        assert not _asks_in(mine) & set(_RETIRED)
        assert _UNRELATED in _asks_in(mine)
        assert theirs.read_bytes() == before

    def test_personal_enable_under_a_project_enable(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        _enablement(tmp_path, Scope.PROJECT).enable()
        shared = _seed_old_rules(tmp_path, _SHARED)
        personal = _seed_old_rules(tmp_path, _PERSONAL)
        before = shared.read_bytes()
        change = _enablement(tmp_path, Scope.LOCAL).enable()
        assert _asks_in(personal) == {_UNRELATED}
        assert shared.read_bytes() == before
        assert change.enable_report() == [
            *(
                f"Permission removed from .claude/settings.local.json: {r}"
                for r in _RETIRED
            ),
            "biff enabled by the project.",
        ]

    @pytest.mark.parametrize("asks", [(), _RETIRED])
    def test_a_tracked_personal_file_never_blocks_turning_biff_on(
        self, tmp_path: Path, asks: tuple[str, ...]
    ) -> None:
        _make_repo(tmp_path)
        _enablement(tmp_path, Scope.PROJECT).enable()
        personal = tmp_path / ".claude" / _PERSONAL
        personal.write_text(json.dumps({"permissions": {"ask": list(asks)}}))
        subprocess.run(  # noqa: S603
            ["git", "-C", str(tmp_path), "add", "-f", str(personal)],  # noqa: S607
            check=True,
            capture_output=True,
        )
        before = personal.read_bytes()
        change = _enablement(tmp_path, Scope.LOCAL).enable()
        assert not change.failed
        assert personal.read_bytes() == before
        report = "\n".join(change.enable_report())
        assert report.startswith("biff enabled by the project.")
        assert ("tracked" in report) == bool(asks)

    def test_an_unreadable_personal_file_never_blocks_turning_biff_on(
        self, tmp_path: Path
    ) -> None:
        _make_repo(tmp_path)
        _enablement(tmp_path, Scope.PROJECT).enable()
        _enablement(tmp_path, Scope.LOCAL).disable()
        (tmp_path / ".claude" / _PERSONAL).write_text("{not json")
        change = _enablement(tmp_path, Scope.LOCAL).enable()
        assert not change.failed
        assert effective_marker(tmp_path) is not None
        assert not (tmp_path / ".punt-labs/local/biff/disabled").exists()
        assert "settings.local.json" in "\n".join(change.enable_report())

    def test_nothing_to_remove_leaves_the_checkout_alone(self, tmp_path: Path) -> None:
        _make_repo(tmp_path)
        _enablement(tmp_path, Scope.PROJECT).enable()
        personal = tmp_path / ".claude" / _PERSONAL
        personal.write_text(json.dumps({"permissions": {"ask": [_UNRELATED]}}))
        exclude = tmp_path / ".git" / "info" / "exclude"
        before = (personal.read_bytes(), exclude.read_bytes())
        _enablement(tmp_path, Scope.LOCAL).enable()
        assert (personal.read_bytes(), exclude.read_bytes()) == before
        assert not (personal.parent / f".{_PERSONAL}.punt-import.lock").exists()

    def test_a_failed_personal_enable_leaves_the_old_rules(
        self, tmp_path: Path
    ) -> None:
        _make_repo(tmp_path)
        _enablement(tmp_path, Scope.PROJECT).enable()
        personal = _seed_old_rules(tmp_path, _PERSONAL)
        before = personal.read_bytes()
        # A directory where the flag belongs makes its removal fail.
        (tmp_path / ".punt-labs" / "local" / "biff" / "disabled").mkdir(parents=True)
        with pytest.raises(OSError, match="disabled"):
            _enablement(tmp_path, Scope.LOCAL).enable()
        assert personal.read_bytes() == before

    @pytest.mark.parametrize("edit", [False, True])
    def test_failed_enable_restores_them(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, edit: bool
    ) -> None:
        _make_repo(tmp_path)
        shared = _seed_old_rules(tmp_path, _SHARED)

        def boom(*_args: object) -> bool:
            if edit:  # an edit since the grant forces the rule-by-rule restore
                data = json.loads(shared.read_text())
                data["user"] = "edit"
                shared.write_text(json.dumps(data))
            msg = "boom"
            raise RuntimeError(msg)

        monkeypatch.setattr(
            checkout_deployments.GitCheckoutDeployments, "deploy_workflow", boom
        )
        with pytest.raises(RuntimeError, match="boom"):
            _enablement(tmp_path, Scope.PROJECT).enable()
        assert _asks_in(shared) == {_UNRELATED, *_RETIRED}
        assert "Bash(biff:*)" not in shared.read_text()
