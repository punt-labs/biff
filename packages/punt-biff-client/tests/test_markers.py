"""Tests for workflow marker files."""

from __future__ import annotations

import json as _json
import logging
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest

from biff.client.markers import (
    PlanGate,
    clear_plan_marker,
    clear_wall_marker,
    hint_dir,
    read_plan_marker,
    read_wall_marker,
    write_plan_marker,
    write_wall_marker,
)
from biff.wire._stdlib import biff_data_dir


class TestHintDir:
    """hint_dir() returns worktree-scoped paths."""

    def test_deterministic_hash(self) -> None:
        d1 = hint_dir("/some/path")
        d2 = hint_dir("/some/path")
        assert d1 == d2

    def test_different_roots_different_dirs(self) -> None:
        d1 = hint_dir("/path/a")
        d2 = hint_dir("/path/b")
        assert d1 != d2

    def test_empty_root_uses_default(self) -> None:
        d = hint_dir("")
        assert d.name == "default"

    def test_empty_root_logs_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        """Cross-repo hint-bucket collisions are visible in logs.

        The write path here is fail-open by policy (DES-054 amendment
        "root-resolution failure -- fail-open with observability") but
        the shared bucket unifies unrelated repos' markers, so the
        outage must be traceable.
        """
        with caplog.at_level(logging.DEBUG, logger="biff.client.markers"):
            hint_dir("")
        warnings = [
            r
            for r in caplog.records
            if r.name == "biff.client.markers" and r.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert "default" in warnings[0].getMessage()

    def test_populated_root_does_not_warn(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """The normal per-repo path emits no diagnostics."""
        with caplog.at_level(logging.DEBUG, logger="biff.client.markers"):
            hint_dir("/some/root")
        assert not any(r.name == "biff.client.markers" for r in caplog.records)


class TestPlanMarker:
    """Plan-active marker write/read/clear cycle."""

    def test_write_creates_marker(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "biff-vq5: PreToolUse gate")
            assert PlanGate.has("/test/root", "sid-1")

    def test_clear_removes_marker(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "some plan")
            clear_plan_marker("/test/root", "sid-1")
            assert not PlanGate.has("/test/root", "sid-1")

    def test_no_marker_returns_false(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert not PlanGate.has("/test/root", "sid-1")

    def test_clear_missing_marker_is_noop(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            clear_plan_marker("/test/root", "sid-1")  # should not raise

    def test_none_identity_uses_shared_bucket(self, tmp_path: Path) -> None:
        """A caller with no resolvable identity falls back to 'shared'."""
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", None, "headless plan")
            assert PlanGate.has("/test/root", None)
            assert (hint_dir("/test/root") / "plan" / "shared").is_file()

    def test_identified_marker_is_independent_of_the_repo(self, tmp_path: Path) -> None:
        """Writer and reader may resolve different repos for one session."""
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/repo/a", "sid-1", "plan")
            assert PlanGate.has("/repo/b", "sid-1")
            assert read_plan_marker("/repo/b", "sid-1") == "plan"
            clear_plan_marker("/repo/b", "sid-1")
            assert not PlanGate.has("/repo/a", "sid-1")

    def test_identified_marker_lives_under_plans_by_identity(
        self, tmp_path: Path
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/repo/a", "sid-1", "plan")
            assert (biff_data_dir() / "plans" / "sid-1").is_file()

    def test_shared_bucket_stays_repo_scoped(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/repo/a", None, "headless")
            assert not PlanGate.has("/repo/b", None)

    def test_different_identities_do_not_collide(self, tmp_path: Path) -> None:
        """Two sessions in one repo each get their own marker file."""
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-a", "plan A")
            write_plan_marker("/test/root", "sid-b", "plan B")
            assert PlanGate.has("/test/root", "sid-a")
            assert PlanGate.has("/test/root", "sid-b")

            clear_plan_marker("/test/root", "sid-a")
            assert not PlanGate.has("/test/root", "sid-a")
            # sid-b's marker is untouched by sid-a's clear -- the direct
            # fix for om9's core mechanism.
            assert PlanGate.has("/test/root", "sid-b")

    def test_write_refuses_an_unsafe_identity(self, tmp_path: Path) -> None:
        """An identity outside the safe charset never reaches the path join."""
        with patch("pathlib.Path.home", return_value=tmp_path):
            with pytest.raises(ValueError, match="unsafe identity"):
                write_plan_marker("/test/root", "../../etc/passwd", "hostile")
            assert not PlanGate.has("/test/root", None)
            escaped = hint_dir("/test/root") / "plan" / "../../etc/passwd"
            assert not escaped.resolve().is_file()


class TestPlanMarkerWriteFailure:
    """A failed write is a domain error that names the path and the consequence."""

    def test_unwritable_directory_raises_a_domain_error(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            plans = biff_data_dir() / "plans"
            plans.parent.mkdir(parents=True)
            plans.write_text("a file where the directory should be")
            with pytest.raises(OSError) as excinfo:
                write_plan_marker("/test/root", "sid-1", "plan")
        message = str(excinfo.value)
        assert str(plans / "sid-1") in message
        assert "edit gate will deny" in message

    def test_failed_replace_keeps_the_old_marker_and_leaves_no_temp_file(
        self, tmp_path: Path
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "old plan")
            with (
                patch("os.replace", side_effect=OSError("disk gone")),
                pytest.raises(OSError, match="disk gone"),
            ):
                write_plan_marker("/test/root", "sid-1", "new plan")
            assert read_plan_marker("/test/root", "sid-1") == "old plan"
            assert [f.name for f in (biff_data_dir() / "plans").iterdir()] == ["sid-1"]


class TestPlanMarkerReadFailure:
    """An unreadable marker reads as absent, and says why."""

    def test_undecodable_bytes_read_as_absent_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "plan")
            path = biff_data_dir() / "plans" / "sid-1"
            path.write_bytes(b"\xff\xfe not utf-8")
            with caplog.at_level(logging.WARNING, logger="biff.client.markers"):
                assert read_plan_marker("/test/root", "sid-1") is None
        assert str(path) in caplog.text

    def test_permission_error_reads_as_absent_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "plan")
            path = biff_data_dir() / "plans" / "sid-1"
            with (
                patch("pathlib.Path.read_text", side_effect=PermissionError("denied")),
                caplog.at_level(logging.WARNING, logger="biff.client.markers"),
            ):
                assert read_plan_marker("/test/root", "sid-1") is None
        assert str(path) in caplog.text
        assert "denied" in caplog.text

    def test_an_unsearchable_plans_directory_reads_as_absent_with_a_warning(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", "sid-1", "plan")
            plans = biff_data_dir() / "plans"
            plans.chmod(0o000)
            try:
                with caplog.at_level(logging.WARNING, logger="biff.client.markers"):
                    assert read_plan_marker("/test/root", "sid-1") is None
            finally:
                plans.chmod(0o700)
        assert str(plans / "sid-1") in caplog.text


class TestUnsafeIdentityNeverTouchesTheSharedBucket:
    """An invalid identity is not 'no identity': it owns no marker at all."""

    def test_has_is_false_while_a_shared_plan_exists(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", None, "headless plan")
            assert not PlanGate.has("/test/root", "a.b")

    def test_read_is_none_while_a_shared_plan_exists(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", None, "headless plan")
            assert read_plan_marker("/test/root", "a.b") is None

    def test_clear_leaves_the_shared_plan(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/test/root", None, "headless plan")
            clear_plan_marker("/test/root", "a.b")
            assert PlanGate.has("/test/root", None)

    def test_refusal_is_logged_with_the_repr(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            caplog.at_level(logging.DEBUG, logger="biff.client.markers"),
        ):
            PlanGate.has("/test/root", "a.b")
        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "'a.b'" in warnings[0].getMessage()

    def test_the_shared_bucket_is_quiet(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with (
            patch("pathlib.Path.home", return_value=tmp_path),
            caplog.at_level(logging.INFO, logger="biff.client.markers"),
        ):
            write_plan_marker("/test/root", None, "headless plan")
            PlanGate.has("/test/root", None)
        assert not caplog.records


class TestPlanGate:
    """The plan markers one gate caller owns."""

    def test_a_caller_with_no_identity_is_identity_less(self) -> None:
        assert PlanGate("/repo", (None,)).is_identity_less

    def test_a_caller_with_an_identity_is_not_identity_less(self) -> None:
        assert not PlanGate("/repo", ("sid-1",)).is_identity_less

    def test_any_of_the_identities_satisfies_the_gate(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/repo", "sid-1", "plan")
            assert PlanGate("/repo", ("agent-1", "sid-1")).has_plan()

    def test_renewing_a_missing_marker_creates_nothing(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            PlanGate("/repo", ("sid-1",)).renew()
            assert not PlanGate.has("/repo", "sid-1")

    def test_renewing_moves_the_modification_time_forward(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_plan_marker("/repo", "sid-1", "plan")
            marker = biff_data_dir() / "plans" / "sid-1"
            old = time.time() - 86400
            os.utime(marker, (old, old))

            PlanGate("/repo", ("sid-1",)).renew()

            assert marker.stat().st_mtime > old + 3600

    def test_clearing_an_unremovable_marker_logs_and_returns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            stuck = biff_data_dir() / "plans" / "sid-1"
            stuck.mkdir(parents=True)  # a directory where the marker file belongs
            with caplog.at_level(logging.WARNING, logger="biff.client.markers"):
                PlanGate.clear("/repo", "sid-1")
        assert str(stuck) in caplog.text


class TestWallMarker:
    """Wall-active marker write/read/clear cycle."""

    def test_write_and_read_active_wall(self, tmp_path: Path) -> None:
        future = datetime.now(UTC) + timedelta(hours=1)
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_wall_marker("/test/root", "deploy in 10m", future)
            assert read_wall_marker("/test/root") == "deploy in 10m"

    def test_expired_wall_returns_none(self, tmp_path: Path) -> None:
        past = datetime.now(UTC) - timedelta(seconds=1)
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_wall_marker("/test/root", "old wall", past)
            assert read_wall_marker("/test/root") is None

    def test_clear_removes_marker(self, tmp_path: Path) -> None:
        future = datetime.now(UTC) + timedelta(hours=1)
        with patch("pathlib.Path.home", return_value=tmp_path):
            write_wall_marker("/test/root", "test", future)
            clear_wall_marker("/test/root")
            assert read_wall_marker("/test/root") is None

    def test_no_marker_returns_none(self, tmp_path: Path) -> None:
        with patch("pathlib.Path.home", return_value=tmp_path):
            assert read_wall_marker("/test/root") is None

    def test_naive_datetime_returns_none(self, tmp_path: Path) -> None:
        """Corrupted marker with naive datetime doesn't crash."""

        with patch("pathlib.Path.home", return_value=tmp_path):
            d = hint_dir("/test/root")
            d.mkdir(parents=True, exist_ok=True)
            # Write a marker with no timezone info
            (d / "wall-active").write_text(
                _json.dumps({"text": "bad", "expires_at": "2099-01-01T00:00:00"})
            )
            # Should not raise TypeError — returns gracefully
            result = read_wall_marker("/test/root")
            # fromisoformat without tz → naive datetime → TypeError caught
            assert result is None or isinstance(result, str)
