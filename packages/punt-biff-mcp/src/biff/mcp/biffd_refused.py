"""The tool error a biffd-backed call raises when biffd gave no answer."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self, final

from fastmcp.exceptions import ToolError

from biff.wire.unloggable import UnloggableError

__all__ = ["BiffdRefusedError"]


@final
@dataclass(frozen=True, slots=True)
class _Unanswered:
    """Why biffd gave no answer, in words that name no other user.

    A reply of biffd's (``refused``) is given as its error code, since its
    message can name the session's owner; a failure made in this process (biffd
    not installed, not running) is given in full, since biffd never saw the call
    and its own log holds nothing of it.
    """

    refused: bool
    why: str
    # None when *exc*'s chain holds biffd's words, which a traceback would print.
    trace: BaseException | None

    @classmethod
    def of(cls, exc: BaseException) -> Self:
        """Return the account of *exc*, looking through the tool errors around it."""
        found = UnloggableError.found_in(exc)
        if found is not None:
            return cls(refused=True, why=found.log_code, trace=None)
        root = cls._root(exc)
        return cls(refused=False, why=f"{type(root).__name__}: {root}", trace=exc)

    @staticmethod
    def _root(exc: BaseException) -> BaseException:
        """Return the failure under the tool errors that wrap it."""
        while isinstance(exc, ToolError) and exc.__cause__ is not None:
            exc = exc.__cause__
        return exc


class BiffdRefusedError(ToolError):
    """biffd gave this process no answer (refused, absent or silent): the tool fails."""

    @staticmethod
    def account(exc: BaseException) -> _Unanswered:
        """Return why biffd gave *exc*'s call no answer, as a log may say it."""
        return _Unanswered.of(exc)
