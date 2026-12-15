"""Smoke tests to verify package imports and basic structure."""

from __future__ import annotations

import biff


def test_package_imports() -> None:
    """Verify the biff package is importable."""

    assert biff.__name__ == "biff"
