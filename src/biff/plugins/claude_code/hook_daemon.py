"""What the session hooks share when they talk to biffd: connector, files, deadline."""

from __future__ import annotations

import asyncio
import logging
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, final

import psutil

from biff._stdlib import biff_data_dir, remove_active_session
from biff.client.connection import ClientIdentity
from biff.client.host import HostConnector
from biff.session_handle import SessionHandleStore
from biff.session_routing import SessionIdError, SessionRouting

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from biff.client.connection import DaemonClient

__all__ = ["DEADLINE_SECONDS", "HookDaemon"]

logger = logging.getLogger(__name__)

DEADLINE_SECONDS: Final = 15.0
"""Seconds from the hook process's start by which it must be done.

SessionEnd's script stops its detached call after 20 s, so the call gives up,
and cleans up after itself, before it is killed mid-request.
"""

_CLOCK_SLACK_SECONDS: Final = 2.0
"""How early a process start time read from the kernel may be.

Linux derives it from jiffies and the boot time, which can put it most of a
second early.  A resumed run starts a Claude Code process, which takes longer.
"""

FLOOR_SECONDS: Final = 1.0
"""The least a hook waits for biffd, however long its own start-up took."""


@final
class HookDaemon:
    """The way one session hook reaches biffd and where it keeps its files."""

    __slots__ = ("_connect", "_deadline", "_handles", "_started", "_unread_dir")

    _connect: Callable[[ClientIdentity], Awaitable[DaemonClient]]
    _unread_dir: Path
    _handles: SessionHandleStore
    _deadline: float
    _started: float

    def __new__(
        cls,
        *,
        connect: Callable[[ClientIdentity], Awaitable[DaemonClient]],
        unread_dir: Path,
        handles: SessionHandleStore,
        deadline: float,
        started: float | None = None,
    ) -> Self:
        """Connect with *connect*, keep files in these places, be done by *deadline*.

        *deadline* counts from *started*, the epoch second the process began, and
        defaults to now.
        """
        self = super().__new__(cls)
        self._connect = connect
        self._unread_dir = unread_dir
        self._handles = handles
        self._deadline = deadline
        self._started = time.time() if started is None else started
        return self

    @classmethod
    def for_host(cls, *, start: bool = True) -> Self:
        """Return the hook's access to this host's biffd."""
        data_root = biff_data_dir()
        connector = HostConnector.for_host()
        return cls(
            connect=connector.connect if start else connector.connect_running,
            unread_dir=data_root / "unread",
            handles=SessionHandleStore(data_root / "sessions"),
            deadline=DEADLINE_SECONDS,
            started=psutil.Process().create_time(),
        )

    @property
    def unread_dir(self) -> Path:
        """Where the per-session unread status files live."""
        return self._unread_dir

    @property
    def handles(self) -> SessionHandleStore:
        """The per-session handle files."""
        return self._handles

    def deadline(self) -> asyncio.Timeout:
        """Return a context that raises ``TimeoutError`` when the budget is spent.

        Interpreter start-up and imports take seconds, so the budget is measured
        from the process's start, not from this call.
        """
        spent = time.time() - self._started
        return asyncio.timeout(max(FLOOR_SECONDS, self._deadline - spent))

    async def client(
        self,
        routing: SessionRouting,
        cwd: str,
        *,
        ends: bool = False,
        run: str = "",
    ) -> DaemonClient:
        """Say hello to biffd as a hook of *routing*'s session, working in *cwd*."""
        identity = ClientIdentity(
            client="hook",
            session_id=routing.session_id,
            cwd=cwd,
            main_agent_id=run,
            ends=ends,
        )
        return await self._connect(identity)

    def forget(self, routing: SessionRouting, key: str | None = None) -> None:
        """Remove the active marker, unread status files and handle of a session.

        *key* is the session key when the caller knows it; else the handle names it.
        """
        if (key := key or self._handles.read(routing)) is not None:
            if self._is_key_of(routing, key):
                remove_active_session(key)
            else:
                logger.warning(
                    "the handle of session %s is a malformed session key; "
                    "its active marker was left",
                    routing.session_id,
                )
        unread = routing.unread_path(self._unread_dir)
        for path in (unread, *map(unread.with_suffix, (".nudged", ".active"))):
            path.unlink(missing_ok=True)
        self._handles.remove(routing)

    def newer_run_holds(self, routing: SessionRouting) -> bool:
        """Return whether a run that began after this hook wrote *routing*'s handle.

        ``claude --resume`` reuses the session id, so the files this hook would
        remove may be the resumed run's.  A handle written after this process
        started cannot be the one the ending run left.
        """
        try:
            written = self._handles.path(routing).stat().st_mtime
        except FileNotFoundError:
            return False
        return written > self._started + _CLOCK_SLACK_SECONDS

    @staticmethod
    def _is_key_of(routing: SessionRouting, key: str) -> bool:
        """Return whether *key* is ``{user}:{routing id}`` of *routing*'s session.

        A handle is a file in a directory the user owns, but its contents become
        a path under ``active/``, so it must be one file name carrying this session's
        routing id.
        """
        user, _, tty = key.partition(":")
        name = key.replace(":", "-")
        return (
            bool(user)
            and tty == routing.routing_id
            and name.isprintable()
            and name not in {".", ".."}
            and Path(name).name == name
        )

    @staticmethod
    def routing_of(data: dict[str, object]) -> SessionRouting | None:
        """Return the session a hook payload names, or ``None`` when it names none.

        A missing or malformed ``session_id`` is the harness failing to declare
        itself, and a hook never breaks over that.
        """
        raw = data.get("session_id")
        try:
            return SessionRouting(raw if isinstance(raw, str) else "")
        except SessionIdError:
            return None

    @staticmethod
    def cwd_of(data: dict[str, object]) -> str:
        """Return the directory the payload says the harness runs in."""
        cwd = data.get("cwd")
        return cwd if isinstance(cwd, str) and cwd else str(Path.cwd())

    @staticmethod
    def run_of(environ: Mapping[str, str]) -> str:
        """Return the harness process id as the run this hook belongs to, or "".

        It is only ever used to refuse an end that is not for the live run, so a
        recycled pid costs nothing worse than a session left to expire.
        """
        pid = environ.get("CLAUDE_PID", "")
        return pid if pid.isdecimal() else ""
