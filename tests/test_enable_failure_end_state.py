"""The real enable command's end state when an activation step fails.

Each case runs the CLI app against a real git repo with a rule already in both
settings files. HOME is redirected so nothing outside the temp directory is read
or written.
"""

from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from biff.__main__ import app
from biff.claude_code.installer import ClaudeCodeInstaller
from biff.cli.runtime import CliInvocation
from biff.commands.enablement import RepoEnablement
from biff.commands.repo_toggle import EnablementToggle
from biff.harness.rollback import ActivationWrites
from biff.harness.rollback.undo import FileState
from biff.wire.marker_paths import Scope
from tests._deployed_registry import deployed_registry
from tests.test_enablement import _make_repo  # pyright: ignore[reportPrivateUsage]
from tests.test_plugins.test_contract import (
    _Tool,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

_SEED = {"permissions": {"ask": ["Bash(ls:*)"]}}
_SHARED = "settings.json"
_LOCAL = "settings.local.json"

runner = CliRunner()


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    root = _make_repo(tmp_path / "repo")
    (root / ".claude").mkdir()
    for name in (_SHARED, _LOCAL):
        (root / ".claude" / name).write_text(json.dumps(_SEED, indent=2) + "\n")
    return root


def git(root: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _file(root: Path, name: str) -> Path:
    return root / ".claude" / name


def _assert_no_lock_ignore_note(output: str) -> None:
    assert "not ignored by git" not in output
    assert "rollback incomplete" not in output


@dataclass(frozen=True)
class _RefusedProjectEnable:
    """A project enable whose settings write is refused with a lock already there."""

    bare: Path
    exit_code: int
    output: str
    exit_types: list[type[BaseException] | None]
    exclude_before: bytes

    @classmethod
    def run(
        cls,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        *,
        gitignore: str | None,
        exclude_rules: str | None = None,
    ) -> _RefusedProjectEnable:
        if os.geteuid() == 0:
            pytest.skip("root ignores directory permissions")
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        claude = bare / ".claude"
        claude.mkdir()
        (claude / "settings.json").write_text("{}")
        (claude / "settings.local.json").write_text("{}")
        (claude / "notes.md").write_text("mine")
        (claude / ".settings.json.punt-import.lock").write_text("")
        if gitignore is not None:
            (bare / ".gitignore").write_text(gitignore)
        exclude = bare / ".git" / "info" / "exclude"
        if exclude_rules is not None:
            exclude.parent.mkdir(parents=True, exist_ok=True)
            exclude.write_text(exclude_rules)
        exclude_before = exclude.read_bytes() if exclude.exists() else b""
        seen: list[type[BaseException] | None] = []
        real_exit = ActivationWrites.__exit__

        def spy(
            self: ActivationWrites,
            exc_type: type[BaseException] | None,
            exc: BaseException | None,
            tb: TracebackType | None,
        ) -> bool | None:
            seen.append(exc_type)
            return real_exit(self, exc_type, exc, tb)

        monkeypatch.setattr(ActivationWrites, "__exit__", spy)
        claude.chmod(0o500)  # the lock opens, but the settings write is refused
        try:
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(bare)]
            )
        finally:
            claude.chmod(0o755)
        return cls(bare, result.exit_code, result.output, seen, exclude_before)

    def status(self) -> str:
        return subprocess.run(  # noqa: S603
            [  # noqa: S607
                "git",
                "-C",
                str(self.bare),
                "status",
                "--porcelain",
                "--untracked-files=all",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout

    def gitignore(self) -> bytes:
        return (self.bare / ".gitignore").read_bytes()

    def exclude(self) -> bytes:
        path = self.bare / ".git" / "info" / "exclude"
        return path.read_bytes() if path.exists() else b""


class TestFailureEndState:
    @pytest.mark.parametrize(
        "failing",
        [
            "biff.commands.checkout_deployments.deploy_git_hooks",
            "biff.commands.checkout_deployments.deploy_ci_workflow",
        ],
    )
    def test_project_failure_restores_both_files(
        self, repo: Path, failing: str
    ) -> None:
        before = {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)}
        with patch(failing, side_effect=OSError("boom")):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(repo)]
            )
        assert result.exit_code != 0
        assert {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)} == before

    def test_a_later_installers_refusal_restores_both_files(self, repo: Path) -> None:
        before = {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)}
        registry = deployed_registry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        change = RepoEnablement(repo, registry, Scope.PROJECT).enable()
        assert change.failed
        assert {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)} == before

    def test_a_clean_local_file_gets_no_lock_file(self, repo: Path) -> None:
        _file(repo, _LOCAL).write_text("{}\n")
        result = runner.invoke(
            app, ["enable", "--scope", "project", "--start", str(repo)]
        )
        assert result.exit_code == 0, result.output
        assert not (repo / ".claude" / ".settings.local.json.punt-import.lock").exists()

    def test_a_failed_project_enable_leaves_no_settings_file_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        with patch(
            "biff.commands.checkout_deployments.deploy_git_hooks",
            side_effect=OSError("boom"),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(bare)]
            )
        assert result.exit_code != 0
        assert not (bare / ".claude" / "settings.json").exists()

    def test_an_incomplete_rollback_reaches_stderr_and_fails_the_exit(
        self, repo: Path
    ) -> None:
        registry = deployed_registry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        with (
            patch.object(CliInvocation, "plugin_registry", return_value=registry),
            patch.object(
                FileState, "restore", side_effect=PermissionError(13, "denied")
            ),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(repo)]
            )
        assert result.exit_code == 1
        assert "rollback incomplete:" in result.stderr
        assert "rollback incomplete:" not in result.stdout

    def test_a_failure_with_an_incomplete_rollback_names_it_in_the_message(
        self, repo: Path
    ) -> None:
        with (
            patch(
                "biff.commands.checkout_deployments.deploy_git_hooks",
                side_effect=OSError("boom"),
            ),
            patch.object(
                FileState, "restore", side_effect=PermissionError(13, "denied")
            ),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(repo)]
            )
        assert result.exit_code != 0
        assert "boom" in result.output
        assert "rollback incomplete:" in result.output

    def test_the_mcp_toggle_returns_the_incomplete_rollback_in_its_text(
        self, repo: Path
    ) -> None:
        registry = deployed_registry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        with patch.object(
            FileState, "restore", side_effect=PermissionError(13, "denied")
        ):
            text = EnablementToggle(registry).enable(repo, scope=Scope.PROJECT)
        assert text.splitlines()[-1].startswith("rollback incomplete: ")

    def test_the_mcp_toggle_returns_an_incomplete_rollback_when_enable_raises(
        self, repo: Path
    ) -> None:
        with (
            patch(
                "biff.commands.checkout_deployments.deploy_git_hooks",
                side_effect=OSError("boom"),
            ),
            patch.object(
                FileState, "restore", side_effect=PermissionError(13, "denied")
            ),
        ):
            text = EnablementToggle(CliInvocation.plugin_registry()).enable(
                repo, scope=Scope.PROJECT
            )
        assert text.splitlines()[0] == "Error: boom"
        assert "rollback incomplete:" in text

    def test_the_mcp_toggle_still_raises_when_the_rollback_was_complete(
        self, repo: Path
    ) -> None:
        with (
            patch(
                "biff.commands.checkout_deployments.deploy_git_hooks",
                side_effect=OSError("boom"),
            ),
            pytest.raises(OSError, match="boom"),
        ):
            EnablementToggle(CliInvocation.plugin_registry()).enable(
                repo, scope=Scope.PROJECT
            )

    def test_the_lock_a_failed_enable_leaves_is_ignored_by_git(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        with patch(
            "biff.commands.checkout_deployments.deploy_git_hooks",
            side_effect=OSError("boom"),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(bare)]
            )
        assert result.exit_code != 0
        assert (bare / ".claude" / ".settings.json.punt-import.lock").exists()
        status = subprocess.run(  # noqa: S603
            ["git", "-C", str(bare), "status", "--porcelain", "--untracked-files=all"],  # noqa: S607
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        assert "punt-import.lock" not in status
        assert ".claude" not in status

    def test_an_unwritable_gitignore_does_not_mask_the_activation_failure(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        if os.geteuid() == 0:
            pytest.skip("root ignores file permissions")
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        (bare / ".gitignore").write_text("")
        (bare / ".gitignore").chmod(0o444)
        with (
            patch(
                "biff.commands.checkout_deployments.deploy_git_hooks",
                side_effect=OSError("boom"),
            ),
            patch.object(
                FileState, "restore", side_effect=PermissionError(13, "denied")
            ),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(bare)]
            )
        assert result.exit_code != 0
        assert "boom" in result.output
        assert "rollback incomplete:" in result.output
        assert "settings lock file is not ignored by git" in result.output

    def test_a_failing_gitignore_step_is_reported_with_its_note(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        if os.geteuid() == 0:
            pytest.skip("root ignores file permissions")
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        (bare / ".gitignore").write_text("")
        (bare / ".gitignore").chmod(0o444)
        result = runner.invoke(
            app, ["enable", "--scope", "project", "--start", str(bare)]
        )
        assert result.exit_code != 0
        assert ".gitignore" in result.output
        assert "settings lock file is not ignored by git" in result.output

    def test_a_returned_refusal_leaves_no_lock_for_git_to_stage(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = _RefusedProjectEnable.run(tmp_path, monkeypatch, gitignore=None)
        assert refused.exit_code == 1
        assert "punt-import.lock" not in refused.status()

    def test_the_refusal_path_is_the_one_that_ran(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = _RefusedProjectEnable.run(tmp_path, monkeypatch, gitignore=None)
        # The journal exited without an exception: the installer returned the refusal.
        assert refused.exit_types == [None]
        assert "Permissions not changed:" in refused.output
        assert "biff not enabled." in refused.output
        assert "Error:" not in refused.output

    def test_an_ignored_lock_leaves_gitignore_and_exclude_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        rule = ".*.punt-import.lock\n"
        refused = _RefusedProjectEnable.run(tmp_path, monkeypatch, gitignore=rule)
        assert (refused.gitignore(), refused.exclude()) == (
            rule.encode(),
            refused.exclude_before,
        )
        assert ".claude/notes.md" in refused.status()
        assert ".claude/settings.local.json" in refused.status()
        _assert_no_lock_ignore_note(refused.output)

    def test_a_lock_ignored_only_by_the_exclude_file_leaves_gitignore_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A different spelling, so a text match in .gitignore finds nothing.
        refused = _RefusedProjectEnable.run(
            tmp_path,
            monkeypatch,
            gitignore="",
            exclude_rules=".claude/.settings.json.punt-import.lock\n",
        )
        assert refused.gitignore() == b""
        assert refused.exclude() == b".claude/.settings.json.punt-import.lock\n"
        assert ".claude/notes.md" in refused.status()
        _assert_no_lock_ignore_note(refused.output)

    def test_a_lock_ignored_only_by_the_global_excludes_file_leaves_gitignore_alone(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        excludes = tmp_path / "global-excludes"
        excludes.write_text(".claude/.settings.json.punt-import.lock\n")
        config = tmp_path / "global-gitconfig"
        config.write_text(f"[core]\n\texcludesFile = {excludes}\n")
        monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
        refused = _RefusedProjectEnable.run(tmp_path, monkeypatch, gitignore="")
        assert refused.gitignore() == b""
        _assert_no_lock_ignore_note(refused.output)

    def test_an_unignored_lock_adds_only_its_own_rule(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        refused = _RefusedProjectEnable.run(tmp_path, monkeypatch, gitignore=None)
        assert refused.gitignore() == b".*.punt-import.lock\n"
        assert ".claude/notes.md" in refused.status()
        assert ".claude/settings.local.json" in refused.status()
        _assert_no_lock_ignore_note(refused.output)

    def test_a_closed_stderr_does_not_replace_the_enable_failure(
        self, repo: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry = deployed_registry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        real_echo = typer.echo

        def echo(*args: object, **kwargs: bool) -> None:
            if kwargs.get("err"):
                raise BrokenPipeError
            real_echo(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr("biff.cli.runtime.typer.echo", echo)
        with (
            patch.object(CliInvocation, "plugin_registry", return_value=registry),
            patch.object(
                FileState, "restore", side_effect=PermissionError(13, "denied")
            ),
        ):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(repo)]
            )
        assert result.exit_code == 1
        assert result.exception is None or isinstance(result.exception, SystemExit)

    def test_local_failure_restores_the_whole_file(self, repo: Path) -> None:
        before = {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)}
        with patch.object(
            RepoEnablement, "_enable_artifacts", side_effect=OSError("boom")
        ):
            result = runner.invoke(app, ["enable", "--start", str(repo)])
        assert result.exit_code != 0
        assert {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)} == before
