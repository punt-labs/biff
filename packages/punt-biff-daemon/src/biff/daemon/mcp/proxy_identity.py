"""Validate the caller declarations shared by the proxy's hooks and MCP."""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from biff.wire.session_routing import ID_RE

if TYPE_CHECKING:
    from starlette.datastructures import Headers


def valid_directory(value: object) -> bool:
    """Accept an absolute directory declaration without consulting the filesystem."""
    return isinstance(value, str) and "\x00" not in value and Path(value).is_absolute()


def _single(headers: Headers, name: str) -> str | None:
    values = headers.getlist(name)
    if len(values) > 1:
        raise ValueError("duplicate identity header")
    return values[0] if values else None


def _registered(headers: Headers, session: str | None) -> bool:
    if session and re.fullmatch(r"biff\.v1\.[0-9a-f]{48}(\.[0-9a-f]{64})?", session):
        if "x-biff-run" in headers:
            raise ValueError("ambiguous MCP run")
        return True
    return False


def _validate_ids(headers: Headers, *, mcp: bool) -> None:
    session = _single(headers, "x-biff-session")
    if mcp and _registered(headers, session):
        return
    if session is not None and not ID_RE.fullmatch(session):
        raise ValueError("invalid session")
    _validate_run(headers)


def _validate_run(headers: Headers) -> None:
    # MCP clients may explicitly send Hello's empty main_agent_id.
    if (run := _single(headers, "x-biff-run")) and not ID_RE.fullmatch(run):
        raise ValueError("invalid run")


def validate_headers(headers: Headers, *, mcp: bool = False) -> None:
    """Reject ambiguous identity before resolving or attaching a session.

    The binding authenticates a local connection, not a mailbox override.
    Ignoring such a request would silently use a different account.

    Raises:
        ValueError: The caller declared an account or ambiguous routing facts.
    """
    if "x-biff-user" in headers:
        raise ValueError("unsupported mailbox declaration")
    _validate_ids(headers, mcp=mcp)
    cwd = _single(headers, "x-biff-cwd")
    if cwd is not None and not valid_directory(cwd):
        raise ValueError("invalid working directory")
