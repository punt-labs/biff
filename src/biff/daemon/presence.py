"""A session's presence row in the relay: created once, recreated when it vanishes."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Self, final

from biff.daemon.row_age import RowAge
from biff.daemon.together import Together
from biff.models import SessionEvent, UserSession
from biff.relay_errors import RELAY_ERRORS
from biff.session_registry import claim_resumable_name
from biff.tty import get_hostname

if TYPE_CHECKING:
    from biff.models import BiffConfig
    from biff.relay import Relay
    from biff.session_routing import SessionRouting

__all__ = ["PresenceRow"]

logger = logging.getLogger(__name__)


@final
class PresenceRow:
    """Keeps one session listed in the relay.

    The row, and the tty name it holds, outlive every connection.  They can
    still vanish while no one is attached (the relay's own expiry, an operator's
    cleanup), so a session that becomes attached again calls :meth:`ensure`.
    """

    __slots__ = ("_age", "_config", "_cwd", "_relay", "_routing")

    _relay: Relay
    _config: BiffConfig
    _routing: SessionRouting
    _cwd: str
    _age: RowAge

    def __new__(
        cls, relay: Relay, config: BiffConfig, routing: SessionRouting, cwd: str
    ) -> Self:
        """Create the presence of *routing*'s session, working in *cwd*."""
        self = super().__new__(cls)
        self._relay = relay
        self._config = config
        self._routing = routing
        self._cwd = cwd
        self._age = RowAge()
        return self

    @property
    def key(self) -> str:
        """The session's relay key."""
        return self._routing.session_key(self._config.user)

    async def ensure(self) -> UserSession:
        """Return the session's row, creating it if the relay has none.

        An existing row is kept and its liveness refreshed; a missing one is
        created with a newly claimed tty name.
        """
        row = await self._relay.get_session(self.key)
        if row is not None:
            await self._relay.heartbeat(self.key)
            return row
        config = self._config
        tty = self._routing.routing_id
        # One instant for both clocks: a session that has run no tool idles
        # from its own start, not from a moment a microsecond apart.
        registered_at = datetime.now(UTC)
        row = UserSession(
            user=config.user,
            tty=tty,
            tty_name=await claim_resumable_name(
                self._relay, config.user, tty, self.key
            ),
            hostname=get_hostname(),
            pwd=self._cwd,
            display_name=config.display_name,
            kind=config.kind,
            launched_by=config.launched_by,
            owner_git=config.owner_git,
            repo=config.repo_name,
            last_active=registered_at,
            last_tool_at=registered_at,
        )
        # Together: none of the three needs another's answer, and each is a round
        # trip.  The hint is saved so the session that attaches next, or a resume
        # after the name is released, claims the same address.
        await Together(
            self._relay.update_session(row),
            self._relay.set_session_tty_hint(config.user, tty, row.tty_name),
            self._login(row),
        ).run()
        self._age.written()
        return row

    async def touch(self, *, opened: bool = False) -> None:
        """Count a command as activity: advance the row's idle clock to now.

        The heartbeat only proves the process is alive; ``last_tool_at`` is what
        ``/who`` shows as idle time and what routes mail, so a command a person
        runs must move it, as attaching a CLI session always did.  *opened*
        marks the command that opened the session: a row written a moment ago
        already holds its time, so that command writes nothing.
        """
        if self._age.holds_command(opened=opened):
            return
        await self._relay.heartbeat(self.key, datetime.now(UTC))

    async def _login(self, row: UserSession) -> None:
        """Record the session's login for ``last``; history must not fail a hello."""
        try:
            await self._relay.append_wtmp(
                SessionEvent(
                    session_key=self.key,
                    event="login",
                    user=row.user,
                    tty=row.tty,
                    tty_name=row.tty_name,
                    hostname=row.hostname,
                    pwd=row.pwd,
                    repo=row.repo,
                )
            )
        except RELAY_ERRORS:
            logger.warning("could not record a login for %s", self.key, exc_info=True)
