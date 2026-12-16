"""What asking a host to start biffd can report."""

from __future__ import annotations

from typing import Literal

__all__ = ["StartOutcome"]

type StartOutcome = Literal["not_installed", "launched"]
