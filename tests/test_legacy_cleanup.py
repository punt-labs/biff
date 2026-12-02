"""``LegacyCleanup``: legacy rules in the settings file a grant does not own."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from biff.plugins.claude_code.legacy_cleanup import LegacyCleanup
from biff.plugins.claude_code.permission_change import PermissionChange
from tests.test_enablement import _make_repo  # pyright: ignore[reportPrivateUsage]

_STALE = ("Bash(biff serve)", "Bash(biff serve:*)")
_GIT = "biff.plugins.claude_code.legacy_cleanup.git_query"


def _seed(root: Path, name: str) -> None:
    (root / ".claude").mkdir(exist_ok=True)
    (root / ".claude" / name).write_text(
        json.dumps({"permissions": {"ask": ["Bash(ls:*)", *_STALE]}})
    )


def _git(root: Path, *args: str) -> None:
    subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=True,
        capture_output=True,
    )


def _git_out(root: Path, *args: str) -> str:
    return subprocess.run(  # noqa: S603
        ["git", "-C", str(root), *args],  # noqa: S607
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _folds_case(directory: Path) -> bool:
    """Return whether *directory*'s volume treats ``a`` and ``A`` as one name."""
    probe = directory / "case-probe"
    probe.write_text("")
    try:
        return (directory / "CASE-PROBE").exists()
    finally:
        probe.unlink()


def _distinct_file_skip_reason(directory: Path) -> str | None:
    """Say why the distinct-file test cannot run here, or ``None`` if it can."""
    if _folds_case(directory):
        return "this volume folds case, so Settings.local.json IS settings.local.json"
    return None


def _index_the_other_spelling(repo: Path) -> None:
    """Put ``Settings.local.json`` in the index, as the same file as the local one.

    Where the volume folds case the two spellings already are one file; where it
    does not, a symlink makes them one.
    """
    local = repo / ".claude" / "settings.local.json"
    if not _folds_case(repo / ".claude"):
        (repo / ".claude" / "Settings.local.json").symlink_to(local.name)
    oid = _git_out(repo, "hash-object", "-w", str(local))
    _git(
        repo,
        "update-index",
        "--add",
        "--cacheinfo",
        f"100644,{oid},.claude/Settings.local.json",
    )


class TestProjectGrant:
    def test_without_a_local_file_nothing_changes(self, tmp_path: Path) -> None:
        change = PermissionChange(changed=("A",))
        assert LegacyCleanup(tmp_path).after_grant(change, local=False) == change

    def test_strips_an_untracked_local_file(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert result.stripped == tuple(("settings.local.json", r) for r in _STALE)

    def test_takes_no_lock_when_there_is_nothing_to_strip(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        (repo / ".claude").mkdir()
        (repo / ".claude" / "settings.local.json").write_text("{}")
        LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert not list((repo / ".claude").glob(".*.lock"))

    @pytest.mark.parametrize(
        "failure", [subprocess.TimeoutExpired("git", 5), FileNotFoundError("git")]
    )
    def test_a_git_that_hangs_or_is_missing_is_a_reported_skip(
        self, tmp_path: Path, failure: Exception
    ) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        before = (repo / ".claude" / "settings.local.json").read_bytes()
        with patch(_GIT, side_effect=failure):
            result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert (repo / ".claude" / "settings.local.json").read_bytes() == before
        assert len(result.notes) == 1
        assert "cannot check whether git tracks it" in result.notes[0]
        assert type(failure).__name__ in result.notes[0]

    def test_a_git_failure_carries_its_exit_code_and_stderr(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        failed = subprocess.CompletedProcess(
            ["git"], 128, b"", b"fatal: detected dubious ownership\n"
        )
        with patch(_GIT, return_value=failed):
            result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert "git exit 128: fatal: detected dubious ownership" in result.notes[0]

    def test_a_tracked_file_that_cannot_be_read_is_named_not_dropped(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        (repo / ".claude").mkdir()
        (repo / ".claude" / "settings.local.json").write_text("{not json")
        _git(repo, "add", "-f", ".claude/settings.local.json")
        result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert len(result.notes) == 1
        assert "git tracks it and it cannot be read" in result.notes[0]

    def test_a_tracked_file_in_another_case_is_a_different_file_here(
        self, tmp_path: Path
    ) -> None:
        # A case-sensitive checkout: Settings.local.json is tracked and distinct.
        if reason := _distinct_file_skip_reason(tmp_path):
            pytest.skip(reason)
        repo = _make_repo(tmp_path)
        (repo / ".claude").mkdir()
        other = repo / ".claude" / "Settings.local.json"
        other.write_text("{}")
        _git(repo, "add", "-f", ".claude/Settings.local.json")
        _seed(repo, "settings.local.json")
        result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert result.stripped == tuple(("settings.local.json", r) for r in _STALE)
        assert other.read_text() == "{}"

    def test_linux_runs_the_distinct_file_test_instead_of_skipping_it(
        self, tmp_path: Path
    ) -> None:
        # Held in a variable so mypy does not narrow the assert away on non-Linux.
        on_linux = sys.platform.startswith("linux")
        if not on_linux:
            pytest.skip("only Linux is required to run the distinct-file test")
        assert _distinct_file_skip_reason(tmp_path) is None

    def test_the_distinct_file_test_skips_on_a_volume_that_folds_case(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:

        def folds(_directory: Path) -> bool:
            return True

        monkeypatch.setattr(sys.modules[__name__], "_folds_case", folds)
        assert _distinct_file_skip_reason(tmp_path) == (
            "this volume folds case, so Settings.local.json IS settings.local.json"
        )

    def test_an_alias_of_the_local_file_in_the_index_counts_as_tracked(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        _index_the_other_spelling(repo)
        before = (repo / ".claude" / "settings.local.json").read_bytes()
        result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert (repo / ".claude" / "settings.local.json").read_bytes() == before
        assert result.stripped == ()
        assert "git tracks this file, so biff did not edit it" in result.notes[0]

    def test_when_the_filesystem_cannot_say_it_fails_closed(
        self, tmp_path: Path
    ) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        _index_the_other_spelling(repo)
        before = (repo / ".claude" / "settings.local.json").read_bytes()
        with patch.object(Path, "samefile", side_effect=PermissionError(13, "denied")):
            result = LegacyCleanup(repo).after_grant(PermissionChange(), local=False)
        assert (repo / ".claude" / "settings.local.json").read_bytes() == before
        assert len(result.notes) == 1
        assert (
            "cannot tell whether a differently spelled index entry is it"
            in (result.notes[0])
        )

    def test_notes_are_appended_to_the_ones_already_there(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        with patch(_GIT, side_effect=FileNotFoundError("git")):
            result = LegacyCleanup(repo).after_grant(
                PermissionChange(notes=("earlier",)), local=False
            )
        assert result.notes[0] == "earlier"
        assert len(result.notes) == 2

    def test_tracked_notes_are_appended_too(self, tmp_path: Path) -> None:
        repo = _make_repo(tmp_path)
        _seed(repo, "settings.local.json")
        _git(repo, "add", "-f", ".claude/settings.local.json")
        result = LegacyCleanup(repo).after_grant(
            PermissionChange(notes=("earlier",)), local=False
        )
        assert result.notes[0] == "earlier"
        assert len(result.notes) == 3


class TestLocalGrant:
    def test_names_the_rules_left_in_the_tracked_file(self, tmp_path: Path) -> None:
        _seed(tmp_path, "settings.json")
        result = LegacyCleanup(tmp_path).after_grant(PermissionChange(), local=True)
        assert result.left_in_shared == _STALE

    def test_never_writes_the_tracked_file(self, tmp_path: Path) -> None:
        _seed(tmp_path, "settings.json")
        before = (tmp_path / ".claude" / "settings.json").read_bytes()
        LegacyCleanup(tmp_path).after_grant(PermissionChange(), local=True)
        assert (tmp_path / ".claude" / "settings.json").read_bytes() == before

    @pytest.mark.parametrize(
        "content", [b"{not json", b"\xff\xfe", b'{"permissions": 1}']
    )
    def test_a_shared_file_that_cannot_be_read_is_a_reported_skip(
        self, tmp_path: Path, content: bytes
    ) -> None:
        (tmp_path / ".claude").mkdir()
        (tmp_path / ".claude" / "settings.json").write_bytes(content)
        result = LegacyCleanup(tmp_path).after_grant(PermissionChange(), local=True)
        assert len(result.notes) == 1
        assert result.notes[0].startswith(
            "Permission cleanup skipped for .claude/settings.json: cannot read it ("
        )

    def test_a_symlinked_shared_file_is_a_reported_skip(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        target = tmp_path / "elsewhere.json"
        target.write_text("{}")
        (tmp_path / ".claude" / "settings.json").symlink_to(target)
        result = LegacyCleanup(tmp_path).after_grant(PermissionChange(), local=True)
        assert "cannot read it" in result.notes[0]
