"""Route a SessionStart or SessionEnd payload to biffd."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Self, final

from biff._stdlib import find_git_root
from biff.checkout_transport import CheckoutTransport
from biff.config_error import ConfigFileError
from biff.plugins.claude_code.daemon_session import DaemonSessionOpener
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.plugins.claude_code.marker_note import UnreadableMarkerNote
from biff.plugins.claude_code.session_errors import SessionNotEndedError

__all__ = ["SessionLifecycle"]

logger = logging.getLogger(__name__)


@final
class SessionLifecycle:
    """What a session hook does with its payload: open or end it through biffd."""

    __slots__ = ("_data",)

    _data: dict[str, object]

    def __new__(cls, data: dict[str, object]) -> Self:
        """Handle the hook payload *data*."""
        self = super().__new__(cls)
        self._data = data
        return self

    def open(self) -> str:
        """Open the session the payload names; return "" or one sentence for the model.

        The sentence says the payload named no usable session id, so nothing was
        opened: the harness failed to declare itself, and a hook never breaks
        session start over that, but the model should know it has no presence.

        Raises:
            ConnectionError: biffd is absent, cannot start, or sent an
                unreadable reply.
            TimeoutError: biffd did not answer in time.
        """
        key = asyncio.run(DaemonSessionOpener.for_host().open(self._data))
        if key is not None:
            return ""
        logger.warning(
            "SessionStart payload has no usable session_id (payload keys: %s); "
            "nothing was opened",
            sorted(self._data),
        )
        return (
            "biff could not open this session: the SessionStart payload names "
            "no usable session id."
        )

    def end(self) -> int:
        """End the session the payload names through biffd.

        Returns how many sessions biffd ended (one, or none when the payload
        names no session, or when biffd was not reached or holds no such
        session: the closer then removed the session's local files itself).

        Raises:
            SessionNotEndedError: biffd refused the end hello (nothing was
                ended or removed), or the end was sent and not confirmed (the
                outcome is unknown: biffd may have ended the session; the
                local files were kept).
        """
        if HookDaemon.routing_of(self._data) is None:
            logger.warning(
                "SessionEnd payload has no usable session_id (payload keys: %s); "
                "nothing was ended",
                sorted(self._data),
            )
            return 0
        outcome = asyncio.run(DaemonSessionCloser.for_host().end(self._data))
        if outcome == "fallback":
            return 0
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

    def checkout_note(self) -> str:
        """Return what the session must be told about this checkout's settings.

        A stale transport, and a marker biff cannot read.  A hook's stderr
        reaches no one, so the context is the only place the session learns that
        biff stays off here for want of a permission.
        """
        cwd = self._data.get("cwd")
        root = find_git_root(Path(cwd) if isinstance(cwd, str) and cwd else None)
        return " ".join(
            filter(
                None,
                (self._transport_note(root), UnreadableMarkerNote(root).text()),
            )
        )

    @staticmethod
    def _transport_note(root: Path | None) -> str:
        """Return one sentence when this checkout or shell still sets a transport.

        Names the setting, never its value.  A config biff cannot read adds no
        note; the log names the file, and the checks that need it say so too.
        """
        try:
            stale = CheckoutTransport.stale(root, os.environ)
        except ConfigFileError as exc:
            # The text is biff's own: the file and the reason, never its content.
            logger.warning("no transport note: %s", exc)
            return ""
        return f"{stale.describe()}." if stale.found else ""

    def end_known_daemon_session(self) -> None:
        """After disable, ask only a running daemon about a saved session."""
        routing = HookDaemon.routing_of(self._data)
        if routing is None:
            return
        daemon = HookDaemon.for_host(start=False)
        if daemon.handles.read(routing):
            asyncio.run(DaemonSessionCloser(daemon).end(self._data, tidy=False))
