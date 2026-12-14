"""Benchmark output for tests that report numbers, visible under ``pytest -s``."""

from __future__ import annotations

import sys

__all__ = ["say"]


def say(text: str = "") -> None:
    """Write one line of a benchmark report to stdout."""
    sys.stdout.write(f"{text}\n")
