"""Whether a relay may open a connection yet."""

from __future__ import annotations

from typing import Self, final

from biff.models import RelayConnectError

__all__ = ["RelayGate"]


@final
class RelayGate:
    """Keeps a relay from dialling until the process is allowed a connection.

    A process whose session biffd holds may use a relay of its own only after
    biffd accepted its hello, which proves its relay settings equal the ones
    biffd was seeded with: credentials go only to that relay.  The relay asks
    the gate where it dials, so nothing above it has to remember to.  Every
    answer of biffd moves it: a refusal or a lost connection closes it, an
    accepted hello opens it, so a biffd restarted on other settings is never
    followed by a dial.
    """

    __slots__ = ("_open",)

    _open: bool

    def __new__(cls, *, is_open: bool = True) -> Self:
        """Make a gate that is *is_open* or closed."""
        self = super().__new__(cls)
        self._open = is_open
        return self

    @property
    def is_open(self) -> bool:
        """Whether a connection may be opened."""
        return self._open

    def open(self) -> None:
        """Allow connections from now on."""
        self._open = True

    def close(self) -> None:
        """Refuse connections from now on, until biffd accepts a hello again."""
        self._open = False

    def require(self) -> None:
        """Raise unless a connection may be opened.

        Raises:
            RelayConnectError: The gate is closed.
        """
        if not self._open:
            msg = (
                "biffd has not accepted this process, so it opens no relay connection; "
                "run `biff daemon status`"
            )
            raise RelayConnectError(msg)
