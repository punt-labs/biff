"""Reset the process globals a server session leaves behind, between tests."""

from __future__ import annotations

from biff.server.process_session import PROCESS_SESSION
from biff.server.tools import _descriptions

__all__ = ["reset_session"]


def reset_session() -> None:
    """Forget the session facts of the process and the in-process poller's globals."""
    PROCESS_SESSION.reset()
    _descriptions._reset_poller_state()
