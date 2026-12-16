"""The unread status file the status bar reads: one JSON file per session."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING

from biff.wire.atomic_file import AtomicFile

if TYPE_CHECKING:
    from biff.client.unread_status import UnreadStatus

logger = logging.getLogger(__name__)

MAX_UNREAD_COUNT: int = 100
"""Maximum unread count written to the status file.

Corresponds to ``maxUnreadCount`` in the Z specification
(notification.tex §4).  Counts above this are clamped.
"""


def write_unread_file(path: Path, status: UnreadStatus) -> None:
    """Write *status* to the JSON status file at *path*.

    Includes ``user``, ``repo``, ``tty_name``, ``biff_enabled``,
    ``plan``, ``server_pid``, and the full ``display_items`` list so the
    status bar can rotate through all items independently using
    time-based indexing.

    ``server_pid`` (this process's own ``os.getpid()``) lets
    ``plugin/hooks/unread-nudge.sh`` detect when the file at *path* was
    written by a different server process than whichever process last
    updated its ``.nudged`` sidecar — the signal the SIGKILL-only gap
    needs (the server's signal handler only re-delivers the signal and
    removes nothing; the SessionEnd hook's ``HookDaemon.forget`` removes the
    files, or biffd does when it ends the session, so an unclean kill that
    runs no hook can otherwise leave a sidecar a later, unrelated session
    inherits through PID reuse). A same-session
    subprocess restart also changes this value and so also resets the
    sidecar — a redundant re-nudge for an unchanged count, not a silently
    suppressed one, which is the safe direction to err.

    Failures are logged but never propagated — tool execution must not
    break because a status file could not be written.
    """
    data: dict[str, object] = {
        "user": status.user,
        "repo": status.repo_name,
        "count": min(status.summary.count, MAX_UNREAD_COUNT),
        "tty_name": status.tty_name,
        "biff_enabled": status.biff_enabled,
        "display_items": [
            {"kind": d.kind, "text": d.text} for d in status.display_items
        ],
        "plan": status.plan,
        "server_pid": os.getpid(),
    }
    try:
        AtomicFile(path).write_if_changed(json.dumps(data, indent=2) + "\n")
    except OSError:
        logger.warning("Failed to write unread status file %s", path, exc_info=True)
