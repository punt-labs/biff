"""What the client asks of the files a running biffd leaves in its run directory."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["RunFiles"]


class RunFiles(Protocol):
    """The recorded port and the secret token of one biffd."""

    @property
    def port_path(self) -> Path:
        """Return where the daemon records the port it listens on."""
        ...

    def read_port(self) -> int:
        """Return the recorded port; refuse a missing or unusable record."""
        ...

    def read_token(self) -> str:
        """Return the shared secret; refuse a missing or unsafe file."""
        ...
