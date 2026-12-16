"""Tests for ``biff.client.unread_dir``."""

from __future__ import annotations

from biff.client.unread_dir import UNREAD_DIR
from biff.wire._stdlib import BIFF_DATA_DIR


def test_unread_files_live_under_the_data_directory() -> None:
    assert UNREAD_DIR == BIFF_DATA_DIR / "unread"
