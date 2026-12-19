"""Hook events no longer require a Python console script."""

from __future__ import annotations

from importlib.metadata import distribution


def test_biff_hook_is_not_installed() -> None:
    scripts = distribution("punt-biff").entry_points.select(group="console_scripts")
    assert "biff-hook" not in scripts.names
