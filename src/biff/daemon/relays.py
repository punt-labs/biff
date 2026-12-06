"""One relay connection per distinct relay target, shared by every session."""

from __future__ import annotations

import asyncio
import logging
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self, final

from biff.daemon.refusal import RefusalError
from biff.frame_reply import ErrorCode
from biff.models import BiffConfig, RelayAuth
from biff.relay_errors import RELAY_ERRORS
from biff.relay_select import RelaySelector

if TYPE_CHECKING:
    from collections.abc import Callable

    from biff.relay import Relay

__all__ = ["RelayFactory", "RelayPool", "RelayTarget", "ResolvedSession"]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RelayTarget:
    """What identifies a relay: a NATS server, its credentials and a repository.

    Two sessions share a connection exactly when their targets are equal.
    ``NatsRelay`` scopes its subjects, presence and wall by repository name, so
    two repositories on one NATS server are two targets; sharing one NATS
    client between them is a later optimization.  A local relay is its own
    target per data directory.
    """

    url: str | None
    auth: RelayAuth | None
    tls_handshake_first: bool
    repo_name: str | None
    data_dir: Path | None


@dataclass(frozen=True)
class ResolvedSession:
    """The configuration a session's hello resolved to."""

    config: BiffConfig
    data_dir: Path
    repo_root: Path | None

    @property
    def target(self) -> RelayTarget:
        """The relay this session talks to."""
        config = self.config
        if config.relay_url:
            return RelayTarget(
                url=config.relay_url,
                auth=config.relay_auth,
                tls_handshake_first=config.relay_tls_handshake_first,
                repo_name=config.repo_name,
                data_dir=None,
            )
        return RelayTarget(
            url=None,
            auth=None,
            tls_handshake_first=False,
            repo_name=None,
            data_dir=self.data_dir,
        )


type RelayFactory = Callable[[ResolvedSession], Relay]


@final
class RelayPool:
    """Opens a relay the first time a target is used and hands it to later users.

    The factory runs without awaiting, so two sessions arriving together for one
    target cannot both open a connection.
    """

    __slots__ = ("_closed", "_factory", "_relays")

    _factory: RelayFactory
    _relays: dict[RelayTarget, Relay]
    _closed: bool

    def __new__(cls, factory: RelayFactory) -> Self:
        """Create an empty pool that builds relays with *factory*."""
        self = super().__new__(cls)
        self._factory = factory
        self._relays = {}
        self._closed = False
        return self

    @staticmethod
    def selecting() -> RelayFactory:
        """Return the factory that builds the relay a session's config selects."""
        return lambda resolved: RelaySelector(
            resolved.config, resolved.data_dir
        ).select(dormant=False)

    @property
    def connection_count(self) -> int:
        """The number of relay connections the pool holds."""
        return len(self._relays)

    def acquire(self, resolved: ResolvedSession) -> Relay:
        """Return the shared relay for *resolved*'s target, opening it once.

        Raises:
            RefusalError: ``relay_closed``: the pool was closed, as the daemon
                is shutting down; a closed pool never reopens.
        """
        if self._closed:
            msg = (
                "the relays are closed because biffd is shutting down; "
                "run the command again"
            )
            raise RefusalError.of(ErrorCode.RELAY_CLOSED, msg)
        target = resolved.target
        relay = self._relays.get(target)
        if relay is None:
            relay = self._factory(resolved)
            self._relays[target] = relay
        return relay

    @staticmethod
    def acquire_after(
        acquire: Callable[[], Relay], failure: Exception, session_id: str
    ) -> None:
        """Run *acquire* after *failure* ended a register for *session_id*.

        A pool that closed meanwhile refuses as ``relay_closed``, which hides
        *failure* from the client: biffd's log keeps its kind and place, never
        its text, which may quote a setting.

        Raises:
            RefusalError: ``relay_closed``, as for :meth:`acquire`.
        """
        try:
            acquire()
        except RefusalError:
            where = traceback.extract_tb(failure.__traceback__)[-1]
            logger.error(
                "session %s: register failed with %s at %s:%s",
                session_id,
                type(failure).__name__,
                where.filename,
                where.lineno,
            )
            raise

    async def close(self) -> None:
        """Close every relay, all at once, so one slow peer does not delay the rest.

        A relay that fails to close for a reason a dead peer explains is logged
        and does not keep the rest open.  Any other failure is a bug: it is
        raised, as an exception group, only after every relay has been closed.

        Raises:
            ExceptionGroup: One or more relays failed to close for a reason that
                is not a relay outage.
        """
        self._closed = True
        relays, self._relays = list(self._relays.values()), {}
        outcomes = await asyncio.gather(*(self._close_one(r) for r in relays))
        if bugs := [exc for exc in outcomes if exc is not None]:
            msg = "relays failed to close"
            raise ExceptionGroup(msg, bugs)

    @staticmethod
    async def _close_one(relay: Relay) -> Exception | None:
        """Close *relay*; return the failure that is a bug, if there was one."""
        try:
            await relay.close()
        except RELAY_ERRORS:
            logger.warning("failed to close a relay", exc_info=True)
        except Exception as exc:
            logger.exception("a relay failed to close")
            return exc
        return None
