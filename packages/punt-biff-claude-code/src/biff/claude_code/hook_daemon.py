"""What the session hooks share when they talk to biffd: connector, files, deadline."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, Self, final

import psutil

from biff.client.host_link import HostLink
from biff.client.identity import ClientIdentity
from biff.client.session_handle import SessionHandleStore
from biff.wire._stdlib import active_dir, biff_data_dir
from biff.wire.run_dir import RunDir
from biff.wire.session_routing import SessionIdError, SessionRouting
from biff.wire.unread import SessionUnread

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from biff.client.connection_port import DaemonConnection

__all__ = ["DEADLINE_SECONDS", "HookDaemon"]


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

    __slots__ = (
        "_account",
        "_connect",
        "_deadline",
        "_handles",
        "_run",
        "_started",
        "_unread_dir",
    )

    _account: tuple[str, str | None, str | None]
    _connect: Callable[[ClientIdentity], Awaitable[DaemonConnection]]
    _unread_dir: Path
    _handles: SessionHandleStore
    _deadline: float
    _started: float
    _run: Callable[[], str]

    def __new__(
        cls,
        *,
        connect: Callable[[ClientIdentity], Awaitable[DaemonConnection]],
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
        self._account = ("", None, None)
        self._connect = connect
        self._unread_dir = unread_dir
        self._handles = handles
        self._deadline = deadline
        self._started = time.time() if started is None else started
        self._run = lambda: cls.run_of(os.environ)
        return self

    @classmethod
    def for_host(
        cls,
        *,
        start: bool = True,
        run: str | None = None,
        account: tuple[str, str | None, str | None] = ("", None, None),
    ) -> Self:
        """Use the request's run and deadline inside biffd, process defaults in CLI."""
        data_root = biff_data_dir()
        connector = HostLink.connector(RunDir.default())
        daemon = cls(
            connect=connector.connect if start else connector.connect_running,
            unread_dir=data_root / "unread",
            handles=SessionHandleStore(data_root / "sessions"),
            deadline=DEADLINE_SECONDS,
            started=psutil.Process().create_time() if run is None else None,
        )
        if run is not None:
            daemon._run = lambda: run
        daemon._account = account
        return daemon

    def save_handle(self, routing: SessionRouting, key: str) -> None:
        """Record both the session key and the run that owns this handle."""
        self._handles.write(routing, key)
        self._handles.write_run(routing, self._run())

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
        expected_session_key: str | None = None,
        current_run_only: Literal[True] | None = None,
    ) -> DaemonConnection:
        """Say hello to biffd as a hook of *routing*'s session, working in *cwd*."""
        user, proof, end_proof = self._account
        identity = ClientIdentity(
            client="hook",
            user=user,
            account_proof=end_proof if ends else proof,
            rollback_proof=None if ends or current_run_only else end_proof,
            session_id=routing.session_id,
            cwd=cwd,
            main_agent_id=self._run(),
            ends=ends,
            expected_session_key=expected_session_key,
            current_run_only=current_run_only,
        )
        return await self._connect(identity)

    @staticmethod
    def expectation(data: dict[str, object]) -> str | None:
        """Keep an invalid explicit constraint distinct from an absent one."""
        if "expected_session_key" not in data:
            return None
        key = data["expected_session_key"]
        return key if isinstance(key, str) else ""

    def forget(self, routing: SessionRouting) -> None:
        """Remove the active marker, unread status files and handle of a session.

        The marker is found by the session's routing id, never by what the handle
        holds: the handle is only a file in the user's directory, and a marker
        must not be stranded because its handle is damaged.
        """
        for marker in active_dir().glob(f"*-{routing.routing_id}"):
            marker.unlink(missing_ok=True)
        stem = self._unread_dir / routing.session_id
        for suffix in SessionUnread.FILE_SUFFIXES:
            stem.with_name(stem.name + suffix).unlink(missing_ok=True)
        self._handles.remove(routing)

    def current_handle(self, routing: SessionRouting) -> str | None:
        """Return the recorded handle only for an exact run match."""
        if self._handles.read_run(routing) != self._run():
            return None
        return self._handles.read(routing)

    def newer_run_holds(self, routing: SessionRouting) -> bool:
        """Return whether another run of the session wrote *routing*'s handle.

        ``claude --resume`` reuses the session id, so the files an ending hook
        would remove may be the resumed run's.  The opener records the run that
        wrote the handle: a different run than *run*, the one this hook ends,
        owns the files.  Without both ids the handle's age against this hook's
        start decides, with some slack for a start time the kernel reports early.
        """
        stored = self._handles.read_run(routing)
        if stored and (run := self._run()):
            return stored != run
        try:
            written = self._handles.path(routing).stat().st_mtime
        except FileNotFoundError:
            return False
        return written > self._started + _CLOCK_SLACK_SECONDS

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
