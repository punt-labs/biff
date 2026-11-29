"""What one server process remembers of its session between tool calls.

Two facts outlive any single tool call and belong to the process, not to a
``ServerState``: the debt of ``tools/list_changed`` notifications still owed to the
client, and the tty name the ``tty`` tool last claimed.  The in-process poller and
biffd's answers both read them.
"""

from __future__ import annotations

from typing import Self, final

from biff.server.handshake_delivery import HandshakeDelivery

__all__ = ["PROCESS_SESSION", "ProcessSession"]


@final
class ProcessSession:
    """The notification debt and tty name of this process."""

    __slots__ = ("_handshake_delivery", "_tty_name")

    _handshake_delivery: HandshakeDelivery
    _tty_name: str

    def __new__(cls) -> Self:
        """Start with no debt and no claimed name."""
        self = super().__new__(cls)
        self._handshake_delivery = HandshakeDelivery()
        self._tty_name = ""
        return self

    @property
    def handshake_delivery(self) -> HandshakeDelivery:
        """The ``tools/list_changed`` debt still owed to the client."""
        return self._handshake_delivery

    @property
    def tty_name(self) -> str:
        """The name the ``tty`` tool last claimed, for the unread file."""
        return self._tty_name

    def set_tty_name(self, name: str) -> None:
        """Record the name the ``tty`` tool claimed."""
        self._tty_name = name

    def reset(self) -> None:
        """Forget the notification debt and the tty name, for test isolation."""
        self._handshake_delivery = HandshakeDelivery()
        self._tty_name = ""


PROCESS_SESSION = ProcessSession()
