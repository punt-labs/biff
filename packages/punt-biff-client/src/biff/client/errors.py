"""What a connection to biffd fails with: a refusal, an unreachable or lost daemon."""

from __future__ import annotations

import os
from dataclasses import dataclass

from biff.client.environment import ClientEnvironment
from biff.wire.frame_reply import ErrorCode
from biff.wire.unloggable import UnloggableError

__all__ = [
    "ConnectionLostError",
    "DaemonError",
    "DaemonUnreachableError",
    "RequestTimeoutError",
    "UnprovenDaemonError",
]


# Not frozen: raising sets ``__traceback__``, which a frozen dataclass rejects.
@dataclass(eq=False)
class DaemonError(UnloggableError):
    """The daemon refused a frame; ``code`` says why."""

    code: ErrorCode
    _message: str

    def __post_init__(self) -> None:
        """Mask relay secrets in the daemon's message; set the log code."""
        self._message = ClientEnvironment.without_secrets(self._message, os.environ)
        self._log_code = f"biffd answered {self.code.value}"
        # BaseException keeps the constructor arguments, so a pickle or a handler
        # that formats ``args`` would otherwise carry the unmasked message.
        super().__init__(self.code, self._message)

    @property
    def rejected_request(self) -> bool:
        """Whether biffd rejected the request before executing the command."""
        return self.code in {
            ErrorCode.BAD_HELLO,
            ErrorCode.INVALID_PARAMS,
            ErrorCode.UNKNOWN_METHOD,
            ErrorCode.UNSUPPORTED_VERSION,
        }

    @property
    def message(self) -> str:
        """The daemon's words, with relay secrets masked."""
        return self._message

    def __str__(self) -> str:
        """Return the daemon's message."""
        return self._message


class UnprovenDaemonError(ConnectionError):
    """The listener did not prove it holds the biffd token; no credential was sent."""


class DaemonUnreachableError(ConnectionError):
    """Nothing answers where biffd should be, or its port record is unusable."""


class ConnectionLostError(ConnectionError):
    """The daemon closed the connection, or answered with something unreadable."""


class RequestTimeoutError(TimeoutError):
    """The daemon did not answer a request in time."""
