"""Validate the caller declarations shared by the proxy's hooks and MCP."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from biff.wire.session_routing import ID_RE

if TYPE_CHECKING:
    from starlette.datastructures import Headers


def valid_directory(value: object) -> bool:
    """Accept an absolute directory declaration without consulting the filesystem."""
    return isinstance(value, str) and "\x00" not in value and Path(value).is_absolute()


def _validate_routing(headers: Headers) -> None:
    # Hello and the hook dispatcher validate the final session ID. MCP
    # clients may explicitly send Hello's empty main_agent_id.
    if (run := headers.get("x-biff-run")) and not ID_RE.fullmatch(run):
        raise ValueError("invalid run")
    if "x-biff-cwd" in headers and not valid_directory(headers["x-biff-cwd"]):
        raise ValueError("invalid working directory")


def validate_headers(headers: Headers) -> None:
    """Reject ambiguous identity before resolving or attaching a session.

    The binding authenticates a local connection, not a mailbox override.
    Ignoring such a request would silently use a different account.

    Raises:
        ValueError: The caller declared an account or ambiguous routing facts.
    """
    if "x-biff-user" in headers:
        raise ValueError("unsupported mailbox declaration")
    for name in ("x-biff-session", "x-biff-run", "x-biff-cwd"):
        if len(headers.getlist(name)) > 1:
            raise ValueError("duplicate identity header")
    _validate_routing(headers)
