"""Reset the process globals a server session leaves behind, between tests."""

from __future__ import annotations

from biff.server.handshake_delivery import HandshakeDelivery
from biff.server.process_session import PROCESS_SESSION

__all__ = ["reset_session"]


def reset_session() -> None:
    """Forget the session facts the process holds."""
    PROCESS_SESSION.reset()
    HandshakeDelivery.reset()
