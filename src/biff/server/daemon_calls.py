"""What every biffd-backed tool does to reach the daemon: one session, one reply."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Self, final

from fastmcp.exceptions import ToolError

from biff.client.connection import DaemonError
from biff.client.failures import FAILURES
from biff.frame_reply import ErrorCode
from biff.unloggable import UnloggableError

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.server.mcp_link import Action, McpLink, Reply
    from biff.server.state import ServerState

__all__ = ["BiffdRefusedError", "DaemonCalls"]

_NO_SESSION: Final = (
    "this call named no session; run biff doctor, then restart the session"
)
_HELD_ELSEWHERE: Final = (
    "; biffd keeps the session on the relay it first used until it restarts: "
    "run biff daemon restart"
)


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


@final
class DaemonCalls:
    """Asks biffd for the session a tool call belongs to, failing as a tool error.

    A biffd that is not installed, did not start, or refused the request is a
    ``ToolError`` whose message names the cause and the command that repairs it,
    so the model and the person see the same thing.
    """

    __slots__ = ("_link", "_state")

    _state: ServerState
    _link: McpLink

    def __new__(cls, state: ServerState, link: McpLink) -> Self:
        """Ask for the sessions of *state* through *link*."""
        self = super().__new__(cls)
        self._state = state
        self._link = link
        return self

    async def ask(self, method: str, **params: JsonValue) -> Reply:
        """Run *method* for the current session and return its reply.

        Raises:
            ToolError: biffd cannot be reached or refused the request.
        """
        try:
            reply = await self._link.ask(self.session(), method, **params)
        except (*FAILURES, DaemonError) as exc:
            raise ToolError(self._said(exc)) from exc
        return reply

    async def look(self, method: str) -> Reply:
        """Run the read-only *method* for the current session, settling no mail.

        Raises:
            ToolError: biffd cannot be reached or refused the request.
        """
        try:
            return await self._link.look(self.session(), method)
        except (*FAILURES, DaemonError) as exc:
            raise ToolError(self._said(exc)) from exc

    async def read(self, then: Action) -> Reply:
        """Read the current session's mail; *then* runs once it is confirmed.

        Raises:
            ToolError: biffd cannot be reached or refused the request.
        """
        try:
            reply = await self._link.read(self.session(), then)
        except (*FAILURES, DaemonError) as exc:
            raise ToolError(self._said(exc)) from exc
        return reply

    def session(self) -> str:
        """Return the session id the current call is bound to.

        Raises:
            ToolError: The call named no session.
        """
        session = self._state.bound_session_id
        if session is None:
            raise ToolError(_NO_SESSION)
        return session

    @staticmethod
    def _said(exc: Exception) -> str:
        """Return what the model and the person are told when biffd refuses."""
        if isinstance(exc, DaemonError) and exc.code is ErrorCode.SESSION_CONFLICT:
            return f"{exc}{_HELD_ELSEWHERE}"
        return str(exc)
