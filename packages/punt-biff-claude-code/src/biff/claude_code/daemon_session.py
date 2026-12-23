"""Open a Claude Code session through biffd: hello, then the files a hook owns."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from biff.claude_code.active_marker import ActiveMarker
from biff.claude_code.daemon_session_end import DaemonSessionCloser
from biff.claude_code.hook_daemon import HookDaemon
from biff.client.errors import DaemonError
from biff.client.failures import FAILURES
from biff.client.unread_file import write_unread_file
from biff.client.unread_status import UnreadStatus
from biff.wire.git_repo import get_repo_common_root, get_repo_slug, sanitize_repo_name
from biff.wire.git_root import find_git_root
from biff.wire.models import UnreadSummary

if TYPE_CHECKING:
    from biff.client.connection_port import DaemonConnection
    from biff.wire.session_routing import SessionRouting

__all__ = ["DaemonSessionOpener"]


@final
class DaemonSessionOpener:
    """Registers a session with biffd and leaves the files the hook owns.

    The hello creates the session's presence row.  A ``status`` request then
    names the key and tty alias biffd chose, and the opener writes the active
    marker, the unread status file and the handle from them.  The connection is
    closed at once: the session outlives it, held for its retention, and the
    MCP server attaches its own connection on its first call.
    """

    __slots__ = ("_daemon",)

    _daemon: HookDaemon

    def __new__(cls, daemon: HookDaemon) -> Self:
        """Open sessions through *daemon*."""
        self = super().__new__(cls)
        self._daemon = daemon
        return self

    @classmethod
    def for_host(cls) -> Self:
        """Return the one for this host's biffd, started on demand."""
        return cls(HookDaemon.for_host())

    async def open(self, data: dict[str, object]) -> str | None:
        """Open the session a SessionStart payload names; return its session key.

        Returns ``None`` when the payload carries no usable ``session_id``: the
        harness failed to declare itself, and a hook never breaks session start
        over that.

        Raises:
            TimeoutError: biffd did not answer within the deadline.
            ConnectionError: biffd is absent, cannot start, or sent an
                unreadable reply.
            DaemonError: biffd refused the hello.
        """
        daemon = self._daemon
        if (routing := daemon.routing_of(data)) is None:
            return None
        where = daemon.cwd_of(data)
        started = False
        try:
            async with daemon.deadline():
                # The run is recorded now, so a late end from an older process is
                # refused.
                client = await daemon.client(
                    routing, where, expected_session_key=daemon.expectation(data)
                )
                started = True  # biffd has the session from the hello on
                status = await self._status(client)
            key = str(status["session_key"])
            self._leave_files(routing, where, key, status)
        except (KeyError, DaemonError, *FAILURES):
            if started:
                await self._abandon(routing, data)
            raise
        return key

    def _leave_files(
        self,
        routing: SessionRouting,
        where: str,
        key: str,
        status: dict[str, object],
    ) -> None:
        daemon = self._daemon
        root = find_git_root(Path(where)) or Path(where)
        repo_name = sanitize_repo_name(get_repo_slug(root) or root.name)
        # The handle and its run come first: an ending hook that finds the marker
        # must find the handle that says which run wrote it.
        daemon.save_handle(routing, key)
        ActiveMarker(repo_name, key, get_repo_common_root(where)).write_logged()
        write_unread_file(
            routing.unread_path(daemon.unread_dir),
            UnreadStatus(
                UnreadSummary(count=0),
                repo_name=repo_name,
                user=str(status["user"]),
                tty_name=str(status["tty_name"]),
                biff_enabled=True,
            ),
        )

    async def _abandon(self, routing: SessionRouting, data: dict[str, object]) -> None:
        """Undo a partial open without removing the files of a newer run."""
        outcome = await DaemonSessionCloser(self._daemon).end(data)
        if outcome in {"refused", "uncertain"} and not self._daemon.newer_run_holds(
            routing
        ):
            self._daemon.forget(routing)

    @staticmethod
    async def _status(client: DaemonConnection) -> dict[str, object]:
        try:
            reply = await client.request("status")
        finally:
            await client.close()
        facts = reply.get("data") if isinstance(reply, dict) else None
        if not isinstance(facts, dict):
            msg = "biffd answered status without the session's facts"
            raise ConnectionError(msg)
        return {**facts}
