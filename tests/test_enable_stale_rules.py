"""The real enable and disable commands against stale ``biff serve`` rules.

A stale rule is stale wherever it lives, so each scope is run through the CLI app
against a real git repo with the rules in both settings files. HOME is redirected
so nothing outside the temp directory is read or written.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
import typer
from typer.testing import CliRunner

from biff.__main__ import app
from biff._cli_runtime import CliInvocation
from biff._enablement_rollback import ActivationWrites
from biff._enablement_rollback.undo import FileState
from biff._stdlib import Scope
from biff.enablement import RepoEnablement
from biff.plugins.claude_code.claude_permissions import BIFF_RULES
from biff.plugins.claude_code.installer import ClaudeCodeInstaller
from biff.plugins.contract import PluginRegistry
from biff.repo_toggle import EnablementToggle
from tests.test_enablement import _make_repo  # pyright: ignore[reportPrivateUsage]
from tests.test_plugins.test_contract import _Tool  # pyright: ignore[reportPrivateUsage]

if TYPE_CHECKING:
    from pathlib import Path
    from types import TracebackType

_STALE = ("Bash(biff serve)", "Bash(biff serve:*)")
_MINE = "Bash(biff serve --port 9000)"
_OTHER = "Bash(ls:*)"
_SEED = {"permissions": {"ask": [_OTHER, _MINE, *_STALE]}}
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


def _ask(root: Path, name: str) -> list[str]:
    data = json.loads(_file(root, name).read_text())
    ask: list[str] = data["permissions"]["ask"]
    return ask


def _run(root: Path, *argv: str) -> list[str]:
    result = runner.invoke(app, [*argv, "--start", str(root)])
    assert result.exit_code == 0, result.output
    return result.output.splitlines()


def _removed(lines: list[str], name: str) -> list[str]:
    prefix = f"Permission removed from .claude/{name}: "
    return [line.removeprefix(prefix) for line in lines if line.startswith(prefix)]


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


class TestBareEnable:
    def test_strips_the_local_file_and_names_it(self, repo: Path) -> None:
        lines = _run(repo, "enable")
        assert _removed(lines, _LOCAL) == list(_STALE)
        assert {_OTHER, _MINE, *BIFF_RULES["ask"]} == set(_ask(repo, _LOCAL))

    def test_never_writes_the_tracked_file(self, repo: Path) -> None:
        before = _file(repo, _SHARED).read_bytes()
        _run(repo, "enable")
        assert _file(repo, _SHARED).read_bytes() == before

    def test_names_what_is_left_in_the_tracked_file_and_the_fix(
        self, repo: Path
    ) -> None:
        lines = _run(repo, "enable")
        assert [
            f"Permission left in .claude/settings.json: {rule}; "
            "run biff enable --scope project to remove it"
            for rule in _STALE
        ] == [line for line in lines if "left in" in line]

    def test_does_not_report_a_user_serve_rule(self, repo: Path) -> None:
        assert not [line for line in _run(repo, "enable") if _MINE in line]

    def test_a_project_that_already_enabled_biff_leaves_both_files_alone(
        self, repo: Path
    ) -> None:
        marker = repo / ".punt-labs" / "biff" / "enabled"
        marker.parent.mkdir(parents=True)
        marker.write_text("")
        before = {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)}
        _run(repo, "enable")
        assert {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)} == before


class TestProjectEnable:
    def test_strips_both_files_and_names_each(self, repo: Path) -> None:
        lines = _run(repo, "enable", "--scope", "project")
        assert _removed(lines, _SHARED) == list(_STALE)
        assert _removed(lines, _LOCAL) == list(_STALE)
        for name in (_SHARED, _LOCAL):
            assert not set(_STALE) & set(_ask(repo, name))
            assert {_OTHER, _MINE} <= set(_ask(repo, name))

    def test_second_run_reports_no_removal(self, repo: Path) -> None:
        _run(repo, "enable", "--scope", "project")
        again = _run(repo, "enable", "--scope", "project")
        assert not [line for line in again if "removed from" in line]


class TestDisable:
    def test_bare_disable_strips_only_the_local_file(self, repo: Path) -> None:
        before = _file(repo, _SHARED).read_bytes()
        lines = _run(repo, "disable")
        assert _removed(lines, _LOCAL) == list(_STALE)
        assert _ask(repo, _LOCAL) == [_OTHER, _MINE]
        assert _file(repo, _SHARED).read_bytes() == before

    def test_project_disable_strips_only_the_shared_file(self, repo: Path) -> None:
        before = _file(repo, _LOCAL).read_bytes()
        lines = _run(repo, "disable", "--scope", "project")
        assert _removed(lines, _SHARED) == list(_STALE)
        assert _ask(repo, _SHARED) == [_OTHER, _MINE]
        assert _file(repo, _LOCAL).read_bytes() == before


class TestOtherFilesTheCleanupMustRespect:
    def test_a_malformed_shared_file_does_not_block_a_bare_enable(
        self, repo: Path
    ) -> None:
        _file(repo, _SHARED).write_text(json.dumps({"permissions": {"ask": "x"}}))
        lines = _run(repo, "enable")
        assert _removed(lines, _LOCAL) == list(_STALE)
        assert not [line for line in lines if "left in" in line]
        assert [
            line
            for line in lines
            if "cleanup skipped for .claude/settings.json" in line
        ]

    def test_a_malformed_shared_file_still_refuses_the_project_enable(
        self, repo: Path
    ) -> None:
        _file(repo, _SHARED).write_text(json.dumps({"permissions": {"ask": "x"}}))
        result = runner.invoke(
            app, ["enable", "--scope", "project", "--start", str(repo)]
        )
        assert result.exit_code != 0
        assert "settings.json" in result.output

    def test_a_tracked_local_file_is_left_alone_and_named(self, repo: Path) -> None:
        git(repo, "add", "-f", ".claude/settings.local.json")
        before = _file(repo, _LOCAL).read_bytes()
        lines = _run(repo, "enable", "--scope", "project")
        assert _file(repo, _LOCAL).read_bytes() == before
        assert _removed(lines, _SHARED) == list(_STALE)
        assert [
            f"Permission left in .claude/settings.local.json: {rule}; "
            "git tracks this file, so biff did not edit it"
            for rule in _STALE
        ] == [line for line in lines if "left in .claude/settings.local" in line]

    def test_a_malformed_local_file_is_a_reported_skip(self, repo: Path) -> None:
        _file(repo, _LOCAL).write_text("{not json")
        lines = _run(repo, "enable", "--scope", "project")
        assert _removed(lines, _SHARED) == list(_STALE)
        skipped = [line for line in lines if "cleanup skipped" in line]
        assert len(skipped) == 1
        assert skipped[0].startswith(
            "Permission cleanup skipped for .claude/settings.local.json: "
        )
        assert "not valid JSON" in skipped[0]
        assert _file(repo, _LOCAL).read_text() == "{not json"


class TestFailureEndState:
    @pytest.mark.parametrize(
        "failing",
        ["biff.enablement.deploy_git_hooks", "biff.enablement.deploy_ci_workflow"],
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
        registry = PluginRegistry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        change = RepoEnablement(repo, registry, Scope.PROJECT).enable()
        assert change.failed
        assert {n: _file(repo, n).read_bytes() for n in (_SHARED, _LOCAL)} == before

    def test_a_clean_local_file_gets_no_lock_file(self, repo: Path) -> None:
        _file(repo, _LOCAL).write_text("{}\n")
        _run(repo, "enable", "--scope", "project")
        assert not (repo / ".claude" / ".settings.local.json.punt-import.lock").exists()

    def test_a_git_that_cannot_answer_does_not_stop_the_project_enable(
        self, repo: Path
    ) -> None:
        before = _file(repo, _LOCAL).read_bytes()
        with patch(
            "biff.plugins.claude_code.legacy_cleanup.git_query",
            side_effect=FileNotFoundError("git"),
        ):
            lines = _run(repo, "enable", "--scope", "project")
        assert _file(repo, _LOCAL).read_bytes() == before
        assert _removed(lines, _SHARED) == list(_STALE)
        assert [line for line in lines if "cannot check whether git tracks" in line]
        assert (repo / ".punt-labs" / "biff" / "enabled").exists()

    def test_a_failed_project_enable_leaves_no_settings_file_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        home = tmp_path / "home"
        home.mkdir()
        monkeypatch.setenv("HOME", str(home))
        bare = _make_repo(tmp_path / "bare")
        with patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")):
            result = runner.invoke(
                app, ["enable", "--scope", "project", "--start", str(bare)]
            )
        assert result.exit_code != 0
        assert not (bare / ".claude" / "settings.json").exists()

    def test_an_incomplete_rollback_reaches_stderr_and_fails_the_exit(
        self, repo: Path
    ) -> None:
        registry = PluginRegistry()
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
            patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")),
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
        registry = PluginRegistry()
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
            patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")),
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
            patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")),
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
        with patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")):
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
            patch("biff.enablement.deploy_git_hooks", side_effect=OSError("boom")),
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
        registry = PluginRegistry()
        registry.register("claude", ClaudeCodeInstaller())
        registry.register("refuser", _Tool("refuser", [], refuses=True))
        real_echo = typer.echo

        def echo(*args: object, **kwargs: bool) -> None:
            if kwargs.get("err"):
                raise BrokenPipeError
            real_echo(*args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr("biff._cli_runtime.typer.echo", echo)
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


def test_a_strip_only_run_logs_a_permissions_change(
    repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    enablement = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.LOCAL)
    enablement.enable()
    _file(repo, _LOCAL).write_text(
        json.dumps(
            {"permissions": {**BIFF_RULES, "ask": [*BIFF_RULES["ask"], *_STALE]}}
        )
    )
    with caplog.at_level(logging.INFO):
        enablement.enable()
    assert [
        r.getMessage() for r in caplog.records if "Enablement operation=" in r.message
    ] == ["Enablement operation=enable outcome=changed changes=permissions"]
