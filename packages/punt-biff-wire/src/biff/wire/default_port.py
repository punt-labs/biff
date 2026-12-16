"""The loopback port biffd listens on unless told otherwise."""

from __future__ import annotations

from typing import Final

__all__ = ["DEFAULT_PORT"]

DEFAULT_PORT: Final = 8424
"""Loopback port of the daemon; the next free one in the 8420 to 8430 block."""
