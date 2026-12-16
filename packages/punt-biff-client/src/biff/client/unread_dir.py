"""The directory where each session's unread-count file lives."""

from __future__ import annotations

from biff.wire._stdlib import BIFF_DATA_DIR

__all__ = ["UNREAD_DIR"]

UNREAD_DIR = BIFF_DATA_DIR / "unread"
