"""What reaching biffd fails with, for every client of it."""

from __future__ import annotations

from typing import Final

__all__ = ["FAILURES"]

FAILURES: Final = (ConnectionError, OSError, TimeoutError, ValueError)
"""What reaching biffd fails with, besides a refusal (``DaemonError``).

Every one reads as a sentence the model and the person can act on: not
installed, did not start, no token, a hello biffd cannot take.
"""
