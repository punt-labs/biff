"""The ``session`` verbs as daemon methods, over the daemon's session records."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from biff.daemon.operations.arrivals_reading import ArrivalsReading
from biff.daemon.operations.channel_check_methods import ChannelCheckMethods
from biff.daemon.operations.session_end import SessionEnd
from biff.daemon.operations.session_host import SessionHost
from biff.daemon.operations.session_verbs import SessionVerbs
from biff.wire.command_result import CommandResult
from biff.wire.session_select import SessionSelector
from biff.wire.tty import get_hostname

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from biff.daemon.domain.params import Params
    from biff.daemon.operations.session_verbs import IdentityLookup
    from biff.daemon.operations.sessions import Session, SessionTable
    from biff.wire.session_store_port import SessionStore

__all__ = ["SessionMethods"]

type Handler = Callable[[Session, SessionVerbs, Params], Awaitable[CommandResult]]


@final
class SessionMethods:
    """Runs ``session_new``, ``session_ls``, ``session_use`` and ``session_end``.

    The daemon owns the records: a caller sends a name or an id and gets back
    the record's row.  A verb runs against the relay and repository of the
    session that asked, and a refusal is a failed result, as for every other
    method.  The repo pointer stays with the caller, so no verb writes it.
    """

    __slots__ = ("_ender", "_live", "_lookup", "_store", "_table")

    _lookup: IdentityLookup | None

    _store: SessionStore
    _ender: SessionEnd
    _live: SessionTable
    _table: dict[str, Handler]

    def __new__(
        cls,
        store: SessionStore,
        live: SessionTable,
        lookup: IdentityLookup | None = None,
    ) -> Self:
        """Serve the verbs over the records in *store*.

        *live* holds the sessions connections are attached to; ending a session
        retires its entry there.
        """
        self = super().__new__(cls)
        self._lookup = lookup
        self._store = store
        self._live = live
        self._ender = SessionEnd(live)
        self._table = {
            "session_new": self._new,
            "session_ls": self._ls,
            "session_use": self._use,
            "session_end": self._ender.end_shell,
            "end": self._ender.end,
            "arrivals": ArrivalsReading.handle,
            "channel_ack": ChannelCheckMethods.ack,
        }
        return self

    @property
    def names(self) -> tuple[str, ...]:
        """The served method names."""
        return tuple(self._table)

    async def call(self, session: Session, method: str, p: Params) -> CommandResult:
        """Run the verb *method* for *session*.

        Raises:
            KeyError: *method* is not one of :attr:`names`.
        """
        try:
            return await self._table[method](session, self._verbs(session), p)
        except ValueError as exc:
            msg = f"Error: {exc}"
            return CommandResult(text=msg, json_data={"error": msg}, error=True)

    def _verbs(self, session: Session) -> SessionVerbs:
        ctx = session.context
        hostname = get_hostname()
        selector = SessionSelector(
            store=self._store,
            pointer=self._store.current_pointer(),
            user=ctx.user,
            repo=ctx.config.repo_name,
            repo_root=ctx.repo_root or Path(session.cwd),
            hostname=hostname,
        )
        host = SessionHost(
            relay=ctx.relay,
            config=ctx.config,
            selector=selector,
            hostname=hostname,
            pwd=session.cwd,
        )
        return SessionVerbs(host, self._lookup)

    @staticmethod
    async def _new(_session: Session, verbs: SessionVerbs, p: Params) -> CommandResult:
        tty = p.text("tty", "")
        allocation = p.text("allocation", "")
        p.done()
        return await verbs.new(tty or None, allocation=allocation)

    @staticmethod
    async def _ls(_session: Session, verbs: SessionVerbs, p: Params) -> CommandResult:
        include_ended = p.flag("include_ended", default=False)
        here = p.flag("here", default=False)
        p.done()
        return await verbs.ls(include_ended=include_ended, here=here)

    @staticmethod
    async def _use(_session: Session, verbs: SessionVerbs, p: Params) -> CommandResult:
        ref = p.text("ref")
        p.done()
        return await verbs.use(ref)
