"""How ``biff doctor`` asks biffd for the live sessions and to check one of them."""

from __future__ import annotations

import asyncio
import math
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from biff.client.connection import ClientIdentity, DaemonClient, DaemonError
from biff.client.nudge import DaemonNudge
from biff.formatting import terminal_safe
from biff.models import UserSession
from biff.run_dir import RunDir

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from pydantic import JsonValue

__all__ = [
    "ChannelAsk",
    "CheckNotSentError",
    "DaemonAsk",
    "SessionsNotListedError",
]

_REQUEST_TIMEOUT_SECONDS = 10.0
"""What an ordinary request to biffd waits for a reply."""

_DAEMON_MARGIN_SECONDS = 15.0
"""How much longer than the wait the client waits: biffd answers after its wait."""

_UNREADABLE = "biffd sent a reply this biff cannot read; run: biff daemon restart"


class CheckNotSentError(ValueError):
    """The check was not sent; the message says why, in words fit for a line."""


class SessionsNotListedError(ValueError):
    """The sessions could not be listed; the message says why, fit for a line."""


class ChannelAsk(Protocol):
    """Lists the live sessions and asks one to prove its channel events arrive."""

    async def live_sessions(self) -> tuple[UserSession, ...]:
        """Return the sessions biffd sees as live.

        Raises:
            SessionsNotListedError: The list could not be had.
        """
        ...

    async def confirmed(self, session_key: str, seconds: float) -> bool:
        """Whether *session_key* acknowledged the check within *seconds*.

        Raises:
            CheckNotSentError: The check could not be sent.
        """
        ...


@final
@dataclass(frozen=True, slots=True)
class _DaemonLine:
    """How the doctor reaches biffd: one fresh client session per request."""

    run_dir: RunDir
    nudge: Callable[[], int]  # starts biffd if it is down; returns its port
    request_timeout: float
    cwd: str
    user: str

    @asynccontextmanager
    async def client(self) -> AsyncGenerator[DaemonClient]:
        """Connect as a fresh session from the doctor's directory; close on exit."""
        port = await asyncio.to_thread(self.nudge)
        client = await DaemonClient.connect(
            run_dir=self.run_dir,
            port=port,
            request_timeout=self.request_timeout,
            identity=ClientIdentity(
                client="cli",
                session_id=str(uuid.uuid4()),
                cwd=self.cwd,
                user=self.user,
            ),
        )
        try:
            yield client
        finally:
            await client.close()


@final
class DaemonAsk:
    """Asks biffd's ``who`` and ``channel_check`` methods; biffd owns the relay.

    The doctor holds no relay: the daemon lists the live sessions, sends the
    check, waits for the session's acknowledgement and answers whether it came.  The
    client's deadline is the wait plus a margin, because the daemon answers only
    after its own wait and the ordinary request timeout would end the call first.
    """

    __slots__ = ("_line",)

    _line: _DaemonLine  # how the doctor reaches biffd

    def __new__(
        cls,
        *,
        user: str,
        run_dir: RunDir,
        nudge: Callable[[], int],
        cwd: str,
        request_timeout: float = _REQUEST_TIMEOUT_SECONDS,
    ) -> Self:
        """Ask as *user* from *cwd*; *nudge* returns the port biffd answers on.

        *request_timeout* is the deadline of an ordinary request, which the check
        outlasts: the check's own deadline is longer.
        """
        self = super().__new__(cls)
        self._line = _DaemonLine(run_dir, nudge, request_timeout, cwd, user)
        return self

    @classmethod
    def for_this_process(cls, user: str | None) -> Self:
        """Return the ask at the default run directory; biffd starts if it is down."""
        run_dir = RunDir.default()

        def start_biffd() -> int:
            return DaemonNudge.for_host(run_dir).ensure_running()

        return cls(
            user=user or "",  # empty: the environment's user, as the CLI does
            run_dir=run_dir,
            nudge=start_biffd,
            cwd=str(Path.cwd().absolute()),
        )

    async def confirmed(self, session_key: str, seconds: float) -> bool:
        """Whether *session_key* acknowledged the check within *seconds*.

        Raises:
            CheckNotSentError: biffd is absent, cannot start, refused the request,
                or could not send the check (it needs the NATS relay).
        """
        try:
            return self._confirmed(await self._ask(session_key, seconds))
        except (OSError, TimeoutError, ValueError, DaemonError) as exc:
            # CheckNotSentError is a ValueError, so every refusal passes here: a
            # reply's text can carry relay-derived bytes, and the doctor prints
            # this message on a terminal line.
            msg = terminal_safe(str(exc)) or type(exc).__name__
            raise CheckNotSentError(msg) from exc

    async def live_sessions(self) -> tuple[UserSession, ...]:
        """Return the sessions biffd lists as live, as ``biff who`` shows them.

        biffd registers this request's own session as live while it answers, so
        that session is left out: the doctor must not check itself.

        Raises:
            SessionsNotListedError: biffd is absent, cannot start, refused the
                request, or answered with something this biff cannot read.
        """
        try:
            async with self._line.client() as client:
                own = self._own_key(await client.request("status"))
                listed = self._sessions(await client.request("who"))
        except (OSError, TimeoutError, ValueError, DaemonError) as exc:
            # Session names are relay-derived; the doctor prints this on a line.
            msg = terminal_safe(str(exc)) or type(exc).__name__
            raise SessionsNotListedError(msg) from exc
        return tuple(s for s in listed if f"{s.user}:{s.tty}" != own)

    async def _ask(self, session_key: str, seconds: float) -> JsonValue:
        async with self._line.client() as client:
            return await client.request_within(
                seconds + _DAEMON_MARGIN_SECONDS,
                "channel_check",
                to=session_key,
                seconds=math.ceil(seconds),  # the method takes whole seconds
            )

    @staticmethod
    def _own_key(reply: JsonValue) -> str:
        data = reply.get("data") if isinstance(reply, dict) else None
        key = data.get("session_key") if isinstance(data, dict) else None
        if not isinstance(key, str):
            raise SessionsNotListedError(_UNREADABLE)
        return key

    @staticmethod
    def _sessions(reply: JsonValue) -> tuple[UserSession, ...]:
        data = DaemonAsk._data(reply, SessionsNotListedError, "list refused")
        if not isinstance(data, list):
            raise SessionsNotListedError(_UNREADABLE)
        return tuple(UserSession.model_validate(item) for item in data)

    @staticmethod
    def _confirmed(reply: JsonValue) -> bool:
        data = DaemonAsk._data(reply, CheckNotSentError, "check refused")
        if not isinstance(data, dict):
            raise CheckNotSentError(_UNREADABLE)
        return data.get("confirmed") is True

    @staticmethod
    def _data(reply: JsonValue, error: type[ValueError], refused: str) -> JsonValue:
        """Return a reply's data, or raise *error* with biffd's refusal or *refused*."""
        if not isinstance(reply, dict):
            raise error(_UNREADABLE)
        if reply.get("error") is True:
            text = reply.get("text")
            raise error(text if isinstance(text, str) else refused)
        return reply.get("data")
