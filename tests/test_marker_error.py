"""An unreadable marker fails a tool call, and a boundary can tell it apart."""

from __future__ import annotations

import pytest
from fastmcp.exceptions import ToolError

from biff.mcp.marker_error import UnreadableMarkerError


def test_an_unreadable_marker_fails_a_tool_call_with_its_path() -> None:
    with pytest.raises(ToolError, match=r"cannot read /repo/\.punt-labs/biff"):
        raise UnreadableMarkerError("biff cannot read /repo/.punt-labs/biff")


def test_an_unreadable_marker_is_not_any_tool_error() -> None:
    assert not isinstance(ToolError("biffd refused"), UnreadableMarkerError)
