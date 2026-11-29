"""The journal that undoes a failed enable: what it restores, and what it admits."""

from __future__ import annotations

import json
import logging
import os
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from biff._enablement_rollback import ActivationWrites
from biff._enablement_rollback.undo import FileState
from biff.plugins.claude_code.claude_permissions import BIFF_RULES, ProjectPermissions

if TYPE_CHECKING:
    from pathlib import Path

_STALE = ("Bash(biff serve)", "Bash(biff serve:*)")


def _settings(root: Path) -> Path:
    return root / ".claude" / "settings.json"


def _seed(root: Path, data: dict[str, object]) -> Path:
    path = _settings(root)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(data))
    return path


def _fail_after_grant(root: Path, *, edit: bool = False) -> None:
    path = _settings(root)
    with pytest.raises(RuntimeError, match="boom"), ActivationWrites() as writes:
        writes.apply_locked(lambda: ProjectPermissions(root).grant(), path)
        if edit:
            data = json.loads(path.read_text())
            data["user"] = "edit"
            path.write_text(json.dumps(data))
        msg = "boom"
        raise RuntimeError(msg)


class TestAFileEditedAfterBiffWroteIt:
    def test_biffs_rules_come_out_and_stripped_rules_go_back_by_rule(
        self, tmp_path: Path
    ) -> None:
        path = _seed(tmp_path, {"permissions": {"ask": ["Bash(ls:*)", *_STALE]}})
        _fail_after_grant(tmp_path, edit=True)
        data = json.loads(path.read_text())
        assert data["user"] == "edit"
        assert set(_STALE) <= set(data["permissions"]["ask"])
        assert not set(BIFF_RULES["allow"]) & set(data["permissions"].get("allow", []))
        assert "Bash(ls:*)" in data["permissions"]["ask"]

    def test_nothing_is_reported_when_the_merge_worked(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _seed(tmp_path, {"permissions": {"ask": [*_STALE]}})
        _fail_after_grant(tmp_path, edit=True)
        assert capsys.readouterr().err == ""

    def test_an_edit_with_no_rule_merge_is_reported_by_file(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = tmp_path / "notes.txt"
        path.write_text("one")
        with pytest.raises(RuntimeError, match="boom"), ActivationWrites() as writes:
            writes.apply(lambda: path.write_text("two"), path)
            path.write_text("three")
            msg = "boom"
            raise RuntimeError(msg)
        assert path.read_text() == "three"
        err = capsys.readouterr().err
        assert err.startswith("rollback incomplete: ")
        assert f"{path}: edited since biff wrote it; left as it is" in err


class TestWhyARestoreIsSkipped:
    def test_a_directory_reached_through_a_link_is_reported(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / "link"
        link.symlink_to(real)
        path = link / "f.txt"
        with pytest.raises(RuntimeError, match="boom"), ActivationWrites() as writes:
            writes.apply(lambda: path.write_text("x"), path)
            msg = "boom"
            raise RuntimeError(msg)
        assert "its directory is reached through a link" in capsys.readouterr().err

    def test_an_unchanged_file_is_logged_not_reported(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        path = tmp_path / "f.txt"
        path.write_text("same")
        with (
            caplog.at_level(logging.DEBUG, logger="biff.enablement"),
            pytest.raises(RuntimeError, match="boom"),
            ActivationWrites() as writes,
        ):
            writes.apply(lambda: path.write_text("same"), path)
            msg = "boom"
            raise RuntimeError(msg)
        assert "it was left unchanged" in caplog.text

    def test_a_file_unreadable_after_the_write_is_reported(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        path = tmp_path / "f.txt"
        path.write_text("one")
        real_read = FileState.read
        reads = {"n": 0}

        def flaky(p: Path) -> FileState | None:
            reads["n"] += 1
            if reads["n"] == 2:
                raise PermissionError(13, "denied")
            return real_read(p)

        with (
            patch.object(FileState, "read", staticmethod(flaky)),
            pytest.raises(RuntimeError, match="boom"),
            ActivationWrites() as w,
        ):
            w.apply(lambda: path.write_text("two"), path)
            msg = "boom"
            raise RuntimeError(msg)
        assert "written but unreadable afterwards" in capsys.readouterr().err

    def test_one_failed_restore_is_summarised_and_the_other_file_is_restored(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        first, second = tmp_path / "a.txt", tmp_path / "b.txt"
        first.write_text("a0")
        second.write_text("b0")
        real_restore = FileState.restore

        def failing(self: FileState, path: Path) -> None:
            if path == first:
                raise PermissionError(13, "denied")
            real_restore(self, path)

        with (
            patch.object(FileState, "restore", failing),
            pytest.raises(RuntimeError, match="boom"),
            ActivationWrites() as w,
        ):
            w.apply(lambda: first.write_text("a1"), first)
            w.apply(lambda: second.write_text("b1"), second)
            msg = "boom"
            raise RuntimeError(msg)
        assert second.read_text() == "b0"
        assert first.read_text() == "a1"
        err = capsys.readouterr().err
        assert err.count("rollback incomplete:") == 1
        assert f"{first}: the restore failed" in err


class TestWhatAFailedGrantLeavesBehind:
    def test_no_claude_directory_and_no_lock(self, tmp_path: Path) -> None:
        _fail_after_grant(tmp_path)
        assert sorted(p.name for p in tmp_path.rglob("*")) == []

    def test_an_existing_claude_directory_stays(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        _fail_after_grant(tmp_path)
        assert sorted(p.name for p in tmp_path.rglob("*")) == [".claude"]

    def test_an_existing_lock_file_stays(self, tmp_path: Path) -> None:
        (tmp_path / ".claude").mkdir()
        lock = tmp_path / ".claude" / ".settings.json.punt-import.lock"
        lock.write_text("")
        _fail_after_grant(tmp_path)
        assert lock.exists()


def test_a_directory_without_search_permission_is_a_skip_not_a_traceback(
    tmp_path: Path,
) -> None:
    from biff.plugins.claude_code.legacy_cleanup import LegacyCleanup
    from biff.plugins.claude_code.permission_change import PermissionChange

    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude").chmod(0)
    try:
        result = LegacyCleanup(tmp_path).after_grant(PermissionChange(), local=False)
    finally:
        (tmp_path / ".claude").chmod(0o755)
    assert len(result.notes) == 1
    assert result.notes[0].startswith(
        "Permission cleanup skipped for .claude/settings.local.json: "
    )
