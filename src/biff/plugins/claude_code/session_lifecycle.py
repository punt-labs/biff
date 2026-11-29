"""Route a SessionStart or SessionEnd payload to biffd or to the in-process path."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Self, final

from biff._stdlib import find_git_root
from biff.mcp_transport import McpTransport
from biff.plugins.claude_code.daemon_session import DaemonSessionOpener
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.repo_transport import RepoTransport

__all__ = ["SessionLifecycle", "SessionNotEndedError"]

logger = logging.getLogger(__name__)


class SessionNotEndedError(RuntimeError):
    """biffd refused the end, or may or may not have taken it.

    Raised after the closer has logged and written the cause to stderr; the hook
    turns it into a non-zero exit status, so a caller that looks at the status
    (a hand run, a test, a wrapper that keeps it) sees that nothing was confirmed.
    """


@final
class SessionLifecycle:
    """What a session hook does with its payload, by the repo's transport setting.

    With ``mcp.transport: daemon`` the session is opened and ended through biffd.
    Otherwise the in-process path runs, as before.
    """

    __slots__ = ("_data",)

    _data: dict[str, object]

    def __new__(cls, data: dict[str, object]) -> Self:
        """Handle the hook payload *data*."""
        self = super().__new__(cls)
        self._data = data
        return self

    def open(self) -> None:
        """Open the session the payload names.

        Raises:
            SystemExit: A transport setting is invalid.
            ConnectionError: biffd is absent, cannot start, or sent an
                unreadable reply.
            TimeoutError: biffd did not answer in time.
        """
        if self._transport() is McpTransport.DAEMON:
            asyncio.run(DaemonSessionOpener.for_host().open(self._data))
        else:
            from biff.session_open import open_session_from_payload  # noqa: PLC0415

            asyncio.run(open_session_from_payload(self._data))

    def end_through_biffd(self) -> int | None:
        """End the session the payload names through biffd, if the transport says so.

        Returns how many sessions biffd's path ended (one, or none when the
        payload names no session, biffd refused the hello, or the end was not
        confirmed), so the caller skips the in-process cleanup; ``None`` leaves
        that cleanup to run.  It is ``None`` for the in-process transport, and
        when biffd could not be asked or holds no such session.  A payload with no
        usable session id is logged and settled here: biffd may hold the session,
        and the sentinel reaper would take a row it still serves.

        Raises:
            SystemExit: A transport setting is invalid.
            SessionNotEndedError: biffd refused the end hello, or the end was sent
                and not confirmed; nothing was ended or removed.
        """
        if self._transport() is not McpTransport.DAEMON:
            return None
        if HookDaemon.routing_of(self._data) is None:
            logger.warning(
                "SessionEnd payload has no usable session_id (payload keys: %s); "
                "nothing was ended and the sentinel reaper was not run",
                sorted(self._data),
            )
            return 0
        outcome = asyncio.run(DaemonSessionCloser.for_host().end(self._data))
        if outcome == "fallback":
            return None
        if outcome != "ended":
            msg = f"session end was {outcome}: biffd did not confirm it"
            raise SessionNotEndedError(msg)
        return 1

    def _transport(self) -> McpTransport:
        cwd = self._data.get("cwd")
        # The checkout's own root, as the MCP server reads it: a linked worktree
        # carries its own config files, which may choose another transport.
        root = find_git_root(Path(cwd) if isinstance(cwd, str) and cwd else None)
        return RepoTransport.of(root, os.environ)
