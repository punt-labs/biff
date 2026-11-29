"""What every biffd-backed tool does to reach the daemon: one session, one reply."""

from __future__ import annotations

from typing import TYPE_CHECKING, Final, Self, final

from fastmcp.exceptions import ToolError

from biff.client.connection import DaemonError
from biff.frame_reply import ErrorCode
from biff.server.mcp_link import FAILURES

if TYPE_CHECKING:
    from pydantic import JsonValue

    from biff.server.mcp_link import Action, McpLink, Reply
    from biff.server.state import ServerState

__all__ = ["BiffdRefusedError", "DaemonCalls"]

_NO_SESSION: Final = (
    "this call named no session; run biff doctor, then restart the session"
)
_REFUSALS: Final = frozenset({ErrorCode.BAD_HELLO, ErrorCode.UNSUPPORTED_VERSION})
_HELD_ELSEWHERE: Final = (
    "; biffd keeps the session on the relay it first used until it restarts: "
    "run biff daemon restart"
)


class BiffdRefusedError(ToolError):
    """biffd did not accept this process, so a tool that needs it cannot run."""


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
            self._answered(exc)
            raise ToolError(self._said(exc)) from exc
        self._state.accept_biffd()
        return reply

    async def read(self, then: Action) -> Reply:
        """Read the current session's mail; *then* runs once it is confirmed.

        Raises:
            ToolError: biffd cannot be reached or refused the request.
        """
        try:
            reply = await self._link.read(self.session(), then)
        except (*FAILURES, DaemonError) as exc:
            self._answered(exc)
            raise ToolError(self._said(exc)) from exc
        self._state.accept_biffd()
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

    def _answered(self, exc: Exception) -> None:
        """Close the relay gate when biffd refused this process or was lost.

        Credentials may go only to the relay biffd was seeded with, and only a
        hello biffd accepted proves this process's settings are those.  One call
        that timed out, or that biffd failed for another reason, says nothing
        against that hello, so the gate stays as it was.
        """
        refused = isinstance(exc, DaemonError) and exc.code in _REFUSALS
        lost = not isinstance(exc, DaemonError | TimeoutError)
        if refused or lost:
            self._state.relay_gate.close()

    @staticmethod
    def _said(exc: Exception) -> str:
        """Return what the model and the person are told when biffd refuses."""
        if isinstance(exc, DaemonError) and exc.code is ErrorCode.SESSION_CONFLICT:
            return f"{exc}{_HELD_ELSEWHERE}"
        return str(exc)
