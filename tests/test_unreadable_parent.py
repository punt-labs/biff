"""An unreadable parent directory is reported, never read as an absent file.

Python 3.14's ``Path.exists(follow_symlinks=False)`` and ``is_file`` answer
``False`` for ``EACCES``. Each enablement check below used them, so a directory
biff could not search looked like "no opt-out, no guide, no workflow" and the
run went on as if it had looked.
"""

from __future__ import annotations

import os
import subprocess
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from biff.cli.runtime import CliInvocation
from biff.commands.ci_workflow import check_workflow_destination
from biff.commands.enablement import RepoEnablement
from biff.commands.vendored_guide import VendoredGuide
from biff.wire._entry import Entry
from biff.wire.marker_paths import Scope

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

pytestmark = pytest.mark.skipif(
    os.geteuid() == 0, reason="root ignores directory permissions"
)


@contextmanager
def _unreadable(directory: Path) -> Generator[None]:
    directory.chmod(0)
    try:
        yield
    finally:
        directory.chmod(0o755)


def _repo(root: Path) -> Path:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), "init", "-q"],  # noqa: S607
        check=True,
        capture_output=True,
    )
    return root


class TestEntry:
    def test_missing_entry_is_absent(self, tmp_path: Path) -> None:
        assert not Entry(tmp_path / "nope").exists

    def test_entry_below_a_file_is_absent(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_text("x")
        assert not Entry(tmp_path / "f" / "g").exists

    def test_dangling_symlink_exists_and_is_not_a_file(self, tmp_path: Path) -> None:
        link = tmp_path / "link"
        link.symlink_to(tmp_path / "gone")
        assert (Entry(link).exists, Entry(link).is_file) == (True, False)

    def test_regular_file_is_a_file(self, tmp_path: Path) -> None:
        (tmp_path / "f").write_text("x")
        assert Entry(tmp_path / "f").is_file

    def test_unreadable_parent_raises_from_exists(self, tmp_path: Path) -> None:
        (tmp_path / "d").mkdir()
        with _unreadable(tmp_path / "d"), pytest.raises(PermissionError):
            assert not Entry(tmp_path / "d" / "f").exists

    def test_unreadable_parent_raises_from_is_file(self, tmp_path: Path) -> None:
        (tmp_path / "d").mkdir()
        with _unreadable(tmp_path / "d"), pytest.raises(PermissionError):
            assert not Entry(tmp_path / "d" / "f").is_file


class TestVendoredGuide:
    @pytest.mark.parametrize("refresh", [False, True])
    def test_validate_reports_an_unreadable_directory(
        self, tmp_path: Path, *, refresh: bool
    ) -> None:
        directory = tmp_path / "guide"
        directory.mkdir()
        guide = VendoredGuide(tmp_path, directory, legacy_ownership=False)
        with _unreadable(directory), pytest.raises(PermissionError):
            guide.validate(refresh=refresh)

    def test_deposit_reports_an_unreadable_directory(self, tmp_path: Path) -> None:
        directory = tmp_path / "guide"
        directory.mkdir()
        guide = VendoredGuide(tmp_path, directory, legacy_ownership=False)
        with _unreadable(directory), pytest.raises(PermissionError):
            guide.deposit(refresh=False)


class TestCiWorkflowDestination:
    def test_an_unreadable_workflows_directory_is_reported(
        self, tmp_path: Path
    ) -> None:
        workflows = tmp_path / ".github" / "workflows"
        workflows.mkdir(parents=True)
        with _unreadable(workflows), pytest.raises(PermissionError):
            check_workflow_destination(tmp_path, replace=False)


class TestEnableChecks:
    def test_an_unreadable_opt_out_directory_refuses_enable(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        shared = repo / ".punt-labs" / "biff"
        shared.mkdir(parents=True)
        toggle = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.PROJECT)
        with _unreadable(shared), pytest.raises(PermissionError) as caught:
            toggle.enable()
        assert caught.value.filename == str(shared.resolve() / "opt-out")

    def test_an_unreadable_disabled_marker_directory_refuses_inherit(
        self, tmp_path: Path
    ) -> None:
        repo = _repo(tmp_path)
        shared = repo / ".punt-labs" / "biff"
        shared.mkdir(parents=True)
        (shared / "enabled").touch()
        local = repo / ".punt-labs" / "local" / "biff"
        local.mkdir(parents=True)
        toggle = RepoEnablement(repo, CliInvocation.plugin_registry(), Scope.LOCAL)
        with _unreadable(local), pytest.raises(PermissionError) as caught:
            toggle.enable()
        assert caught.value.filename == str(local.resolve() / "disabled")
