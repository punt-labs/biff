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
from biff.plugins.claude_code.session_errors import SessionNotEndedError
from biff.repo_transport import RepoTransport
from biff.session_routing import SessionRouting

__all__ = ["SessionLifecycle"]

logger = logging.getLogger(__name__)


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
        payload names no session), so the caller skips the in-process cleanup;
        ``None`` leaves that cleanup to run.  It is ``None`` for the in-process
        transport, and when biffd could not be asked or holds no such session.  A
        payload with no usable session id is logged and settled here: biffd may
        hold the session, and the sentinel reaper would take a row it still serves.
        A refused hello, or an end sent and not confirmed, does not return: it
        raises (below).

        Raises:
            SystemExit: A transport setting is invalid.
            SessionNotEndedError: biffd refused the end hello (nothing was
                ended or removed), or the end was sent and not confirmed (the
                outcome is unknown: biffd may have ended the session; the local
                files were kept).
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
        if outcome == "refused":
            msg = "biffd refused the session end; nothing was ended or removed"
            raise SessionNotEndedError(msg)
        if outcome != "ended":
            msg = (
                "the session end was sent and biffd did not confirm it; the "
                "outcome is unknown and the local files were kept"
            )
            raise SessionNotEndedError(msg)
        return 1

    def only_session(self) -> SessionRouting | None:
        """Return the one session a sentinel cleanup may take, or ``None`` for all.

        With the daemon transport a window of the same checkout may be live, so
        the cleanup that follows a missing biffd is limited to the payload's own
        session.  The in-process transport has no such limit.
        """
        if self._transport() is McpTransport.DAEMON:
            return HookDaemon.routing_of(self._data)
        return None

    def end_known_daemon_session(self) -> None:
        """After disable, ask only a running daemon about a saved session."""
        routing = HookDaemon.routing_of(self._data)
        if routing is None:
            return
        daemon = HookDaemon.for_host(start=False)
        if daemon.handles.read(routing):
            asyncio.run(DaemonSessionCloser(daemon).end(self._data, tidy=False))

    def _transport(self) -> McpTransport:
        cwd = self._data.get("cwd")
        # The checkout's own root, as the MCP server reads it: a linked worktree
        # carries its own config files, which may choose another transport.
        root = find_git_root(Path(cwd) if isinstance(cwd, str) and cwd else None)
        return RepoTransport.of(root, os.environ)
