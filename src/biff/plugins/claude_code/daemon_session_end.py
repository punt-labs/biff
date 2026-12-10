"""End a Claude Code session through biffd and clear the files its hooks left."""

from __future__ import annotations

import logging
import os
import sys
from typing import TYPE_CHECKING, Literal, Self, final

from biff.client.connection import DaemonError
from biff.client.failures import FAILURES
from biff.frame_reply import ErrorCode
from biff.plugins.claude_code.hook_daemon import HookDaemon
from biff.unloggable import UnloggableError

if TYPE_CHECKING:
    from biff.session_routing import SessionRouting

__all__ = ["DaemonSessionCloser", "EndOutcome"]

type EndOutcome = Literal["ended", "replaced", "uncertain", "refused", "fallback"]
"""What came of asking biffd to end a session.

``ended``: it is ended; ``replaced``: it belongs to a newer run, which biffd
left as it is (so the newer run's local files and plan must be kept);
``uncertain``: the end was sent and may or may not have happened; ``refused``:
biffd answered the hello with a refusal and ended nothing; ``fallback``: biffd
was not reached or holds no such session, so the closer removed the session's
local files itself.
"""

logger = logging.getLogger(__name__)


@final
class DaemonSessionCloser:
    """Asks biffd to end the session a SessionEnd payload names.

    The hello says it only ends: biffd attaches it to the session it holds, on
    the relay that session lives on, and creates or revives nothing, so a relay
    setting changed since the session opened, or presence the MCP server already
    removed, does not matter.  The hello also names the run the hook belongs to,
    and only the session's current run ends it.  biffd deletes the presence row,
    forwards the unread mail to its owner's mailbox and frees the tty alias.

    The local files (active marker, unread status files, handle) are removed only
    once biffd confirms the end.  When biffd was never reached, or holds no such
    session, the local files go at once and nothing else remains to clean up;
    once the end request was sent the outcome is uncertain, so the files are left
    for biffd's retention sweep, which forwards the mail the same way.
    """

    __slots__ = ("_daemon",)

    _daemon: HookDaemon

    def __new__(cls, daemon: HookDaemon) -> Self:
        """End sessions through *daemon*."""
        self = super().__new__(cls)
        self._daemon = daemon
        return self

    @classmethod
    def for_host(cls) -> Self:
        """Return the one for this host's biffd, started on demand."""
        return cls(HookDaemon.for_host())

    async def end(self, data: dict[str, object], *, tidy: bool = True) -> EndOutcome:
        """End the session *data* names and say what came of it.

        With *tidy* false a session biffd could not be asked about keeps its local
        files (a checkout that is off ends only what it can reach, and a later run
        may reach it).

        ``fallback`` means biffd was not reached (absent, too slow) or holds no
        such session: the local files are removed.  A refusal of the
        hello (relay settings that differ from biffd's, another protocol) ends
        nothing and keeps the local files, because biffd was
        reached and its retention sweep finishes the session.  Every failure is
        logged, a refusal at ERROR, and a refusal or an unconfirmed end is also
        written to stderr.
        """
        daemon = self._daemon
        if (routing := daemon.routing_of(data)) is None:
            return "fallback"
        sent = False
        try:
            async with daemon.deadline():
                client = await daemon.client(
                    routing,
                    daemon.cwd_of(data),
                    ends=True,
                    run=daemon.run_of(os.environ),
                )
                try:
                    sent = True
                    await client.request("end")
                finally:
                    await client.close()
        except DaemonError as exc:
            if exc.code is ErrorCode.SESSION_REPLACED:
                logger.warning(
                    "session %s belongs to a newer run; left as it is: %s",
                    routing.session_id,
                    UnloggableError.loggable(exc),
                )
                return "replaced"
            if sent and exc.code is not ErrorCode.SESSION_ENDED:
                return self._uncertain(routing, exc)
            if not sent:
                return self._not_ended(routing, exc, tidy=tidy)
        except FAILURES as exc:
            if sent:
                return self._uncertain(routing, exc)
            return self._not_ended(routing, exc, tidy=tidy)
        self._forget(routing)
        return "ended"

    def _forget(self, routing: SessionRouting) -> None:
        """Remove the session's local files; say so when that fails, never raise."""
        try:
            self._daemon.forget(routing)
        except OSError as exc:
            logger.warning(
                "could not remove the local files of session %s: %s (%s)",
                routing.session_id,
                exc,
                type(exc).__name__,
            )
            self._tell(routing, f"could not remove its local files ({exc})")

    def _uncertain(self, routing: SessionRouting, cause: Exception) -> EndOutcome:
        """Keep the files and say so: the end was sent and not confirmed."""
        logger.warning(
            "session %s may or may not have ended: %s; its files are kept "
            "and biffd's retention sweep finishes it",
            routing.session_id,
            UnloggableError.loggable(cause),
        )
        self._tell(routing, f"may not have ended ({cause}); its files are kept")
        return "uncertain"

    def _not_ended(
        self, routing: SessionRouting, cause: Exception, *, tidy: bool
    ) -> EndOutcome:
        """Settle a hello that failed before the end was sent.

        A refusal means biffd was reached and ended nothing, so nothing is
        cleaned up and the files stay for its retention sweep.  Any other failure
        means biffd holds nothing to end or was never reached: the local files go
        now.
        """
        name = routing.session_id
        if isinstance(cause, DaemonError) and cause.code is not ErrorCode.SESSION_ENDED:
            logger.error(
                "biffd refused to end session %s: %s; nothing was ended or removed "
                "and biffd's retention sweep finishes it",
                name,
                UnloggableError.loggable(cause),
            )
            self._tell(
                routing, f"biffd refused to end it ({cause}); nothing was removed"
            )
            return "refused"
        keeps = self._daemon.newer_run_holds(routing, self._daemon.run_of(os.environ))
        if tidy and not keeps:
            self._forget(routing)
            self._tell(
                routing,
                "could not reach biffd; its local files were removed and its "
                "presence row may linger until biffd's retention sweep runs",
            )
        logger.warning(
            "could not end session %s through biffd: %s; %s",
            name,
            UnloggableError.loggable(cause),
            self._what_became_of_the_files(tidy=tidy, keeps=keeps),
        )
        return "replaced" if keeps else "fallback"

    @staticmethod
    def _what_became_of_the_files(*, tidy: bool, keeps: bool) -> str:
        if keeps:
            return "left its local files: a newer run of the session holds them"
        return "removed its local files" if tidy else "left its local files"

    @staticmethod
    def _tell(routing: SessionRouting, what: str) -> None:
        """Say on stderr what became of the session, for whoever runs the hook."""
        sys.stderr.write(f"biff: session {routing.session_id} {what}\n")
ession_id} {what}\n")
