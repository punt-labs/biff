"""The failure of reading biff's enablement markers."""

from __future__ import annotations

from typing import final

from fastmcp.exceptions import ToolError

__all__ = ["UnreadableMarkerError"]


@final
class UnreadableMarkerError(ToolError):
    """An enablement marker exists that biff may not read.

    Neither on nor off is known, so it never reads as off.  A ToolError so a
    tool call fails with it; its own type so a boundary that logs can tell a
    local permission problem from a failure asking biffd.
    """
