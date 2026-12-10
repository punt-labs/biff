"""Route a SessionStart or SessionEnd payload to biffd."""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Self, final

from biff.plugins.claude_code.daemon_session import DaemonSessionOpener
from biff.plugins.claude_code.daemon_session_end import DaemonSessionCloser
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.plugins.claude_code.session_errors import SessionNotEndedError

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.plugins.claude_code.daemon_session_end import EndOutcome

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

    def end(self, on_settled: Callable[[], None] | None = None) -> int:
        """End the session the payload names through biffd.

        Returns how many sessions biffd ended (one, or none when the payload
        names no session, when biffd was not reached or holds no such session
        (the closer then removed the session's local files itself), or when a
        newer run of the session holds it).

        *on_settled*, when given, runs once the outcome is known and before any
        error is raised, unless the session belongs to a newer run: that run's
        plan must survive this exit.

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
            _settle(on_settled, "fallback")
            return 0
        outcome = asyncio.run(DaemonSessionCloser.for_host().end(self._data))
        _settle(on_settled, outcome)
        if outcome in ("fallback", "replaced"):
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

    def end_known_daemon_session(
        self, on_settled: Callable[[], None] | None = None
    ) -> None:
        """After disable, ask only a running daemon about a saved session.

        *on_settled* follows the rule of :meth:`end`.
        """
        routing = HookDaemon.routing_of(self._data)
        if routing is None:
            _settle(on_settled, "fallback")
            return
        daemon = HookDaemon.for_host(start=False)
        if not daemon.handles.read(routing):
            _settle(on_settled, "fallback")
            return
        outcome = asyncio.run(DaemonSessionCloser(daemon).end(self._data, tidy=False))
        _settle(on_settled, outcome)


def _settle(on_settled: Callable[[], None] | None, outcome: EndOutcome) -> None:
    """Run *on_settled* unless the session's current run belongs to a newer run."""
    if on_settled is not None and outcome != "replaced":
        on_settled()
