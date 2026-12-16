"""Tests for ``biff.wire.marker_paths``."""

from __future__ import annotations

from pathlib import Path

from biff.wire.marker_paths import Scope, enabled_marker_path, scope_dir


class TestMarkerPaths:
    def test_project_scope_is_the_shared_directory(self, tmp_path: Path) -> None:
        assert scope_dir(tmp_path, Scope.PROJECT) == tmp_path / ".punt-labs" / "biff"

    def test_local_scope_is_the_checkout_private_directory(
        self, tmp_path: Path
    ) -> None:
        assert scope_dir(tmp_path, Scope.LOCAL) == (
            tmp_path / ".punt-labs" / "local" / "biff"
        )

    def test_the_enabled_marker_is_in_the_shared_directory(
        self, tmp_path: Path
    ) -> None:
        assert enabled_marker_path(tmp_path) == (
            tmp_path / ".punt-labs" / "biff" / "enabled"
        )

    def test_scope_values_are_the_toggle_words(self) -> None:
        assert {s.value for s in Scope} == {"project", "local"}
