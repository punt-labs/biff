"""Tests for ``biff.unread_dir``."""

from __future__ import annotations

from biff._stdlib import BIFF_DATA_DIR
from biff.unread_dir import UNREAD_DIR


def test_unread_files_live_under_the_data_directory() -> None:
    assert UNREAD_DIR == BIFF_DATA_DIR / "unread"
