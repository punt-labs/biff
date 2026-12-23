"""Read a hook's JSON payload from stdin and write its JSON response to stdout."""

from __future__ import annotations

import json
import logging
import os
import select
import sys
from typing import Literal, cast

__all__ = [
    "emit",
    "hook_context",
    "post_tool_use_context",
    "read_hook_input",
]

type _HookEvent = Literal[
    "PostToolUse", "PreCompact", "SessionStart", "UserPromptSubmit"
]

logger = logging.getLogger(__name__)


def read_hook_input() -> dict[str, object]:
    """Read JSON hook payload from stdin (non-blocking).

    Uses ``select`` + ``os.read`` to avoid blocking forever when the
    caller does not close the stdin pipe.  Never calls
    ``sys.stdin.read()`` which blocks until EOF.

    Strategy: wait up to 100ms for initial data, then read available
    bytes in chunks with a 50ms inter-chunk timeout.  Stops as soon
    as no more data arrives — does not require EOF.
    """
    try:
        # Wait up to 100ms for initial data.
        if not select.select([fd := sys.stdin.fileno()], [], [], 0.1)[0]:
            return {}
        # Read available data in chunks (50ms inter-chunk timeout).
        chunks: list[bytes] = []
        while chunk := os.read(fd, 65536):
            chunks.append(chunk)
            if not select.select([fd], [], [], 0.05)[0]:
                break
        if not (raw := b"".join(chunks).decode()).strip():
            return {}
        data = json.loads(raw)
        if isinstance(data, dict):
            return cast("dict[str, object]", data)
    except (json.JSONDecodeError, UnicodeDecodeError):
        pass
    except (OSError, ValueError):
        logger.error("hook_input_read_failed")
        return {}
    logger.warning("hook_input_malformed")
    return {}


def emit(output: dict[str, object]) -> None:
    """Write JSON hook response to stdout."""
    json.dump(output, sys.stdout)
    sys.stdout.write("\n")


def hook_context(event: _HookEvent, context: str) -> dict[str, object]:
    """Build hook output with ``additionalContext`` for any event."""
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": context,
        }
    }


def post_tool_use_context(context: str) -> dict[str, object]:
    """Build PostToolUse hook output with ``additionalContext`` only."""
    return hook_context("PostToolUse", context)
