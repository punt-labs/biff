"""How ``biff doctor`` asks biffd for the live sessions and to check one of them."""

from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, final

from pydantic import ValidationError

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.host_link import HostLink
from biff.client.identity import ClientIdentity
from biff.wire._formatting import terminal_safe
from biff.wire.models import UserSession
from biff.wire.run_dir import RunDir

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

__all__ = [
    "ChannelAsk",
    "CheckNotSentError",
    "DaemonAsk",
    "SessionsNotListedError",
]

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

    async def close(self) -> None:
        """Release whatever the asks held; no ask follows."""
        ...


@final
@dataclass(frozen=True, slots=True)
class _Where:
    """Which biffd the doctor asks, and as whom."""

    run_dir: RunDir
    nudge: Callable[[], int]  # starts biffd if it is down; returns its port
    request_timeout: float
    cwd: str
    user: str

    async def connect(self) -> DaemonClient:
        """Start biffd if it is down and connect as a fresh session."""
        port = await asyncio.to_thread(self.nudge)
        return await DaemonClient.connect(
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


@final
class _DaemonLine:
    """The doctor's one connection to biffd for a run, as one session.

    Every request of a run shares the connection, so a run registers one session
    with biffd, not one per check, and biffd never closes one check's connection
    for another's: checks sent together must not each connect.
    """

    __slots__ = ("_client", "_opening", "_where")

    _client: DaemonClient | None  # None until the first request opens it
    _opening: asyncio.Lock
    _where: _Where

    def __new__(cls, where: _Where) -> Self:
        """Connect to the biffd *where* names, on the first request."""
        self = super().__new__(cls)
        self._client = None
        self._opening = asyncio.Lock()
        self._where = where
        return self

    async def client(self) -> DaemonClient:
        """Return the connection, opening it (and starting biffd) the first time."""
        async with self._opening:
            if self._client is None:
                self._client = await self._where.connect()
            return self._client

    async def close(self) -> None:
        """Close the connection if one was opened; the session stays stored."""
        async with self._opening:
            client, self._client = self._client, None
        if client is not None:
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
        request_timeout: float = DaemonClient.REQUEST_TIMEOUT_SECONDS,
    ) -> Self:
        """Ask as *user* from *cwd*; *nudge* returns the port biffd answers on.

        *request_timeout* is the deadline of an ordinary request, which the check
        outlasts: the check's own deadline is longer.
        """
        self = super().__new__(cls)
        self._line = _DaemonLine(_Where(run_dir, nudge, request_timeout, cwd, user))
        return self

    @classmethod
    def for_this_process(cls, user: str | None) -> Self:
        """Return the ask at the default run directory; biffd starts if it is down."""
        run_dir = RunDir.default()

        def start_biffd() -> int:
            return HostLink().nudge(run_dir).ensure_running()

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

        biffd lists the doctor's own session as live while it answers, so that
        session is left out: the doctor must not check itself.

        Raises:
            SessionsNotListedError: biffd is absent, cannot start, refused the
                request, or answered with something this biff cannot read.
        """
        try:
            client = await self._line.client()
            own = self._own_key(await client.request("status"))
            listed = self._sessions(await client.request("who"))
        except (OSError, TimeoutError, ValueError, DaemonError) as exc:
            # Session names are relay-derived; the doctor prints this on a line.
            msg = terminal_safe(str(exc)) or type(exc).__name__
            raise SessionsNotListedError(msg) from exc
        return tuple(s for s in listed if f"{s.user}:{s.tty}" != own)

    async def _ask(self, session_key: str, seconds: float) -> JsonValue:
        client = await self._line.client()
        return await client.request_within(
            seconds + _DAEMON_MARGIN_SECONDS,
            "channel_check",
            to=session_key,
            seconds=math.ceil(seconds),  # the method takes whole seconds
        )

    async def close(self) -> None:
        """Close the connection the run shared."""
        await self._line.close()

    @staticmethod
    def _own_key(reply: JsonValue) -> str:
        data = DaemonAsk._data(reply, SessionsNotListedError, "status refused")
        key = data.get("session_key") if isinstance(data, dict) else None
        if not isinstance(key, str):
            raise SessionsNotListedError(_UNREADABLE)
        return key

    @staticmethod
    def _sessions(reply: JsonValue) -> tuple[UserSession, ...]:
        data = DaemonAsk._data(reply, SessionsNotListedError, "list refused")
        if not isinstance(data, list):
            raise SessionsNotListedError(_UNREADABLE)
        try:
            return tuple(UserSession.model_validate(item) for item in data)
        except ValidationError as exc:
            # pydantic's dump runs its lines together and quotes the row.
            raise SessionsNotListedError(_UNREADABLE) from exc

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
