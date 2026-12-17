"""Register the session a hello opens: its relay row, org view and context."""

from __future__ import annotations

from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.session_key import SessionKey
from biff.daemon.operations.cli_context import CliContext
from biff.daemon.operations.heartbeat import Heartbeat
from biff.daemon.operations.orgs import OrgRepos
from biff.daemon.operations.presence import PresenceRow
from biff.daemon.operations.push_feed import PushFeed
from biff.daemon.operations.sessions import Session, SessionTable
from biff.daemon.operations.talk_channel import TalkChannel
from biff.wire.session_routing import SessionRouting

if TYPE_CHECKING:
    from biff.daemon.domain.relay_port import Relay
    from biff.daemon.operations.harness_record_port import HarnessRecordStore
    from biff.daemon.operations.relays import ResolvedSession
    from biff.daemon.operations.stamp_reader import StampReader
    from biff.wire.frame_client import Hello

__all__ = ["SessionRegistrar"]

_TALK_CHECK_SECONDS = 2.0


@final
class SessionRegistrar:
    """Create sessions whose timers run at one heartbeat and org-refresh pace."""

    __slots__ = ("_heartbeat", "_org_refresh")

    _heartbeat: float
    _org_refresh: float

    def __new__(cls, *, heartbeat_interval: float, org_refresh_interval: float) -> Self:
        """Create a registrar of sessions that heartbeat every *heartbeat_interval*."""
        self = super().__new__(cls)
        self._heartbeat = heartbeat_interval
        self._org_refresh = org_refresh_interval
        return self

    @classmethod
    def table(
        cls,
        *,
        heartbeat_interval: float,
        org_refresh_interval: float,
        records: HarnessRecordStore,
    ) -> SessionTable:
        """Create an empty table whose sessions run their timers at these intervals.

        *records* keeps each harness session from its hello to its end.
        """
        registrar = cls(
            heartbeat_interval=heartbeat_interval,
            org_refresh_interval=org_refresh_interval,
        )
        return SessionTable(registrar=registrar, records=records)

    async def register(
        self,
        hello: Hello,
        resolved: ResolvedSession,
        relay: Relay,
        stamp: StampReader,
    ) -> Session:
        """Create the session *hello* names and make sure the relay lists it.

        An existing relay row (left by an earlier daemon run) is kept and its
        liveness refreshed; a missing one is created.
        """
        config = resolved.config
        routing = SessionRouting(hello.session_id, role=SessionKey.of(hello).role)
        presence = PresenceRow(relay, config, routing, hello.cwd)
        row = await presence.ensure()
        orgs = OrgRepos(relay, config.orgs, self._org_refresh)
        await orgs.refresh()
        context = CliContext(
            relay=relay,
            config=config,
            session_key=presence.key,
            user=config.user,
            tty=routing.routing_id,
            tty_name=row.tty_name,
            org_repos=orgs.current,
            repo_root=resolved.repo_root,
            roles=resolved.roles,
            keys=resolved.keys,
            activation=resolved.activation,
        )
        # A talk peer is checked more often than a heartbeat is due, so a hang-up
        # is seen within seconds.
        talk_interval = min(self._heartbeat, _TALK_CHECK_SECONDS)
        parts = Session.Parts(
            presence=presence,
            orgs=orgs,
            talk=TalkChannel(
                relay=relay,
                session_key=context.session_key,
                talk=context.talk,
                interval=talk_interval,
            ),
            push=PushFeed.of(context, talk_interval),
            pulse=Heartbeat(relay, context.session_key, stamp, self._heartbeat),
        )
        return Session(
            hello=hello, target=resolved.target, context=context, parts=parts
        )
