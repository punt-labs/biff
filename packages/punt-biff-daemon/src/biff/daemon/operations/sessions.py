"""Session records: one per session id, attached by any number of clients."""

from __future__ import annotations

import asyncio
from collections import Counter, defaultdict
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Self, final

from biff.daemon.domain.outbox import Outbox
from biff.daemon.domain.refusal import RefusalError
from biff.daemon.domain.run_ledger import RunLedger
from biff.daemon.domain.session_key import SessionKey
from biff.daemon.domain.tasks import spawn_supervised
from biff.daemon.operations.attachment import Attachment
from biff.daemon.operations.session_admission import check_held, check_new
from biff.daemon.operations.session_hold import SessionHold, SessionLife
from biff.wire.frame_reply import ErrorCode
from biff.wire.session_id import CLAUDE_CODE_ROLE, CLI_ROLE, derive_routing_id

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Sequence
    from contextlib import AbstractAsyncContextManager

    from biff.daemon.operations.cli_context import CliContext
    from biff.daemon.operations.harness_record_port import HarnessRecordStore
    from biff.daemon.operations.heartbeat import Heartbeat
    from biff.daemon.operations.orgs import OrgRepos
    from biff.daemon.operations.presence import PresenceRow
    from biff.daemon.operations.push_feed import PushFeed
    from biff.daemon.operations.relays import RelayPool, RelayTarget, ResolvedSession
    from biff.daemon.operations.session_registrar import SessionRegistrar
    from biff.daemon.operations.talk_channel import TalkChannel
    from biff.wire.frame_client import Hello
    from biff.wire.models import Message

__all__ = ["Session", "SessionStatus", "SessionTable"]


@dataclass(frozen=True)
class SessionStatus:
    """What the daemon reports about one session."""

    session_id: str
    user: str
    attached: int
    run: str


@final
class Session:
    """A session's record: identity, context and the connections attached to it.

    A dropped connection detaches; it never ends the session.  The relay row
    and the tty name outlive every connection, and are recreated if they vanish
    while no one is attached.
    """

    __slots__ = (
        "__weakref__",
        "_attachments",
        "_beat",
        "_context",
        "_cwd",
        "_hold",
        "_life",
        "_orgs",
        "_outbox",
        "_presence",
        "_pulse",
        "_push",
        "_runs",
        "_session_id",
        "_talk",
        "_target",
    )

    @dataclass(frozen=True, slots=True)
    class Parts:
        """What a session is built from: its rows, subscriptions and heartbeat."""

        presence: PresenceRow
        orgs: OrgRepos
        talk: TalkChannel
        push: PushFeed
        pulse: Heartbeat

    _session_id: str
    _cwd: str
    _target: RelayTarget
    _context: CliContext
    _presence: PresenceRow
    _orgs: OrgRepos
    _outbox: Outbox
    _talk: TalkChannel
    _push: PushFeed
    _runs: RunLedger
    _attachments: set[Attachment]
    _pulse: Heartbeat
    _beat: asyncio.Task[None] | None
    _hold: SessionHold
    _life: SessionLife

    def __new__(
        cls,
        *,
        hello: Hello,
        target: RelayTarget,
        context: CliContext,
        parts: Parts,
    ) -> Self:
        """Create the record of the session *hello* registered."""
        session_id = hello.session_id
        self = super().__new__(cls)
        self._session_id = session_id
        self._cwd = hello.cwd
        self._target = target
        self._context = context
        self._presence = parts.presence
        self._orgs = parts.orgs
        self._outbox = Outbox(retains=context.relay.consumes_on_fetch)
        self._talk = parts.talk
        self._push = parts.push
        self._runs = RunLedger(hello.main_agent_id)
        self._attachments = set()
        self._pulse = parts.pulse
        self._beat = None
        self._hold = SessionHold()
        self._life = SessionLife()
        return self

    @property
    def session_id(self) -> str:
        """The id the harness gave the session."""
        return self._session_id

    @property
    def cwd(self) -> str:
        """The directory the client that registered the session runs in."""
        return self._cwd

    @property
    def context(self) -> CliContext:
        """The context every command of this session runs in."""
        return self._context

    @property
    def run(self) -> str:
        """The main agent id of the session's current run."""
        return self._runs.current

    @property
    def outbox(self) -> Outbox:
        """Mail fetched for this session and not yet delivered."""
        return self._outbox

    @property
    def talk(self) -> TalkChannel:
        """The session's talk subscription, and the notices it raises."""
        return self._talk

    @property
    def push(self) -> PushFeed:
        """The session's push subscriptions: wakes for its poll, channel checks."""
        return self._push

    @property
    def hold(self) -> SessionHold:
        """The session's holds: requests running, the end, mail moving."""
        return self._hold

    @property
    def life(self) -> SessionLife:
        """When the session ended, and how long it has been dormant."""
        return self._life

    @property
    def is_dormant(self) -> bool:
        """Whether no connection is attached."""
        return not self._attachments

    def holds_read(self, reader: Attachment) -> bool:
        """Keep only a live reader's reservation, even when a sibling stays."""
        return (
            reader in self._attachments
            and reader.is_current
            and not self._life.is_ended
        )

    def requests(self, method: str) -> AbstractAsyncContextManager[None]:
        """Hold the session open for one request, which ``end`` does not.

        An agent's session that is ended refuses it: the end deleted the row,
        which nothing may rebuild.  A shell's session is let through, its end being
        the shell's own command, which goes on.
        """
        return self._hold.requests(
            counted=method != "end", refuse=self.is_agent and self._life.is_ended
        )

    @property
    def is_agent(self) -> bool:
        """Whether this is an agent's session, not a shell's."""
        return self._context.tty == derive_routing_id(
            self._session_id, CLAUDE_CODE_ROLE
        )

    @property
    def status(self) -> SessionStatus:
        """The session as the daemon reports it."""
        return SessionStatus(
            session_id=self._session_id,
            user=self._context.user,
            attached=len(self._attachments),
            run=self.run,
        )

    def check_same(self, resolved: ResolvedSession, *, named: bool) -> None:
        """Refuse a hello that would move this session to another user or relay.

        *named*: the hello stated its user.  One that did not joins the session
        as the user it already has: biffd named it once, and a later resolution
        can differ for a reason that is not the caller's (``gh`` failing or
        timing out this time), which must not lock the session's own clients out.

        Raises:
            RefusalError: The hello names the same session id for another
                user, or for another relay target.
        """
        owner = f"session {self._session_id} already belongs to {self._context.user}"
        if named and resolved.config.user != self._context.user:
            msg = f"{owner}, not {resolved.config.user}; use a different session id"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)
        if resolved.target != self._target:
            msg = f"{owner} on another relay; use a different session id"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)

    def check_ends_for(self, hello: Hello) -> None:
        """Refuse an end that is not for this session's user and current run.

        A client that states no run ends for whatever run is current.

        Raises:
            RefusalError: The hello names another user, or a run that is not the
                session's current one.
        """
        user = hello.user.strip()  # login trims the override, so logout must too
        if user and user != self._context.user:
            msg = f"session {self._session_id} belongs to {self._context.user}"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)
        self._runs.check_current(self._session_id, hello.main_agent_id)

    async def revive(self) -> None:
        """Recreate the relay row if it vanished while no one was attached."""
        row = await self._presence.ensure()
        if row.tty_name != self._context.tty_name:
            self._context = self._context.with_tty_name(row.tty_name)

    async def touch(self) -> None:
        """Count a command from a shell as activity on the session's presence row."""
        await self._presence.touch()

    def end_attachments(self) -> None:
        """Tell every connection attached that the session ended."""
        for held in tuple(self._attachments):
            held.end()

    def attach(self, run: str) -> Attachment:
        """Attach a connection claiming *run*, starting a new run if it differs.

        A new run releases the previous run's subscriptions, ends its
        connections, retires its id, and keeps every durable record.  A retired
        id is refused for good: a replaced run that obeys "reconnect" must start
        a new run, not evict the current one.  A client that claims no run
        neither replaces nor is replaced.

        Raises:
            RefusalError: *run* is the id of a run that was replaced.
        """
        if self._runs.admit(self._session_id, run):
            self._life.proxy.invalidate()
            for held in tuple(self._attachments):
                if held.replaced_by(run):
                    held.replace()
        return self.attach_as(run)

    def attach_as(self, run: str) -> Attachment:
        """Attach a connection that claims *run* without admitting it.

        The run is not recorded, so it cannot replace the session's current run.
        A connection that ends the session uses this: when a newer run is
        admitted later, this one is replaced like any other of the older run, and
        its end is refused.
        """
        attachment = Attachment(self, run)
        self._attachments.add(attachment)
        self._talk.start()
        self._push.start()
        if self._beat is None or self._beat.done():
            self._beat = spawn_supervised(
                self._pulse.run(self._refresh_orgs), f"heartbeat {self._session_id}"
            )
        return attachment

    def detach(self, attachment: Attachment) -> None:
        """Forget *attachment*; when no connection remains, stop heartbeating.

        The last client to leave also ends a talk it left open: the session's
        peer is told, and the session is idle for its next client.
        """
        self._attachments.discard(attachment)
        if not self._attachments:
            self._life.mark_idle()
            self._talk.stop()
            self._push.stop()
            spawn_supervised(self._hang_up(), f"talk hang-up {self._session_id}")
            if self._beat is not None:
                self._beat.cancel()
                self._beat = None

    async def _hang_up(self) -> None:
        """End the talk left open, unless a client attached in the meantime."""
        if self.is_dormant:
            await self._talk.hang_up(self._context)

    async def _refresh_orgs(self) -> None:
        """Follow the organization's repositories as the heartbeat finds them."""
        if await self._orgs.refresh():
            self._context = self._context.with_org_repos(self._orgs.current)


@final
class SessionTable:
    """Every session the daemon holds, get-or-create by session id and role."""

    __slots__ = (
        "_locks",
        "_records",
        "_registrar",
        "_sessions",
        "_sink",
        "_users",
    )

    _registrar: SessionRegistrar
    _records: HarnessRecordStore
    _sink: Callable[[Session, Sequence[Message]], object] | None
    _sessions: dict[SessionKey, Session]
    _locks: defaultdict[SessionKey, asyncio.Lock]
    _users: Counter[SessionKey]

    def __new__(
        cls,
        *,
        registrar: SessionRegistrar,
        records: HarnessRecordStore,
    ) -> Self:
        """Create an empty table whose new sessions *registrar* registers.

        *records* keeps each harness session from its hello to its end.
        """
        self = super().__new__(cls)
        self._registrar = registrar
        self._records = records
        self._sink = None
        self._sessions = {}
        self._locks = defaultdict(asyncio.Lock)
        self._users = Counter()
        return self

    @property
    def statuses(self) -> tuple[SessionStatus, ...]:
        """Every session the daemon holds."""
        return tuple(s.status for s in self._sessions.values())

    async def open(
        self,
        hello: Hello,
        resolved: ResolvedSession,
        relays: RelayPool,
        *,
        restoring: bool = False,
        registration: str | None = None,
    ) -> Attachment:
        """Attach the connection *hello* describes to its session.

        *restoring*: the session's record already exists (a restart is building
        the session again), so it is left as it is until the session is
        registered.

        A second client of the same session id and role attaches to the existing
        record; the table never holds two records for one key, and an attach
        never changes another session's record.  A shell and an agent that share
        a session id are two sessions.  A relay is acquired only for a
        session that is new, so a refused hello opens no connection.

        Raises:
            RefusalError: The session id belongs to another user or relay.
        """
        async with self.guard(SessionKey.of(hello)):
            return await self.open_guarded(
                hello, resolved, relays, restoring=restoring, registration=registration
            )

    async def open_guarded(
        self,
        hello: Hello,
        resolved: ResolvedSession,
        relays: RelayPool,
        *,
        restoring: bool = False,
        registration: str | None = None,
    ) -> Attachment:
        """Do :meth:`open` for a caller that already holds the guard of the key."""
        key = SessionKey.of(hello)
        session = self._sessions.get(key)
        reopened = session is not None
        if session is None:
            check_new(hello, resolved.config.user, key, registration)
            relay = relays.acquire(resolved)  # refuses before anything is kept
            with self._records.kept_while_opening(
                hello, keep=key.role != CLI_ROLE and not restoring
            ):
                try:
                    session = await self._registrar.register(
                        hello,
                        resolved,
                        relay,
                        self._records.activity_stamp(hello.session_id),
                    )
                except Exception as exc:
                    # A closed pool refuses here as relay_closed.
                    relays.acquire_after(
                        partial(relays.acquire, resolved), exc, hello.session_id
                    )
                    raise
                # The relays may have closed while register awaited one: a
                # closed pool refuses this as relay_closed too.  A presence
                # row it wrote stays on the relay until its liveness lapses.
                relays.acquire(resolved)
            self._sessions[key] = session
            if self._sink is not None:
                session.outbox.seal(partial(self._sink, session))
        else:
            self._check_held(session, hello, registration)
            session.check_same(resolved, named=bool(hello.user))
            if session.is_dormant:
                await session.revive()
        if hello.client == "cli" and not hello.passive:
            await session.touch()
        attachment = session.attach(hello.main_agent_id)
        if reopened and key.role != CLI_ROLE:
            self._records.attached(key, session.run)
        return attachment

    @staticmethod
    def _check_held(session: Session, hello: Hello, registration: str | None) -> None:
        # Wire clients have no proxy field. A bare proxy ID supplies "".
        if registration is not None and not session.life.proxy.admits(
            registration, hello, session.cwd, session.run
        ):
            msg = "MCP registration no longer matches the live run"
            raise RefusalError.of(ErrorCode.SESSION_CONFLICT, msg)
        check_held(hello, session.context.session_key, session.cwd, session.run)

    def release(self, attachment: Attachment) -> None:
        """Let go of a connection; a harness session left with none is dormant now."""
        session = attachment.session
        attachment.detach()
        if session.is_agent and session.is_dormant:
            key = SessionKey(session.session_id, CLAUDE_CODE_ROLE)
            self._records.mark(key, datetime.now(UTC))

    def seal(self, sink: Callable[[Session, Sequence[Message]], object]) -> None:
        """Seal every outbox, and the outbox of every session created from now on.

        For a daemon that is stopping: mail fetched after this goes to *sink*.
        """
        self._sink = sink
        for session in self._sessions.values():
            session.outbox.seal(partial(sink, session))

    async def attach_ending(self, hello: Hello) -> Attachment:
        """Attach a client that only means to end the session *hello* names.

        The session is the one the daemon holds, on the relay it lives on; the
        hello's directory is not resolved, so a relay setting changed since the
        session opened does not matter, and nothing is created or revived.

        Raises:
            RefusalError: The daemon holds no such session, it belongs to another
                user, or the run the client ends for is not the session's.
        """
        key = SessionKey.of(hello)
        async with self.guard(key):
            session = self._sessions.get(key)
            if session is None:
                msg = f"biffd holds no session {hello.session_id}; nothing to end"
                raise RefusalError.of(ErrorCode.SESSION_ENDED, msg)
            self._check_held(session, hello, None)
            session.check_ends_for(hello)
            return session.attach_as(hello.main_agent_id)

    def holding(self, session_id: str) -> Session | None:
        """Return the shell session *session_id* if the daemon holds it."""
        return self._sessions.get(SessionKey(session_id, CLI_ROLE))

    def retire(self, session_id: str, *, spare: Session | None = None) -> None:
        """Forget the shell session *session_id*, which was ended."""
        self.forget(SessionKey(session_id, CLI_ROLE), spare=spare)

    def forget(self, key: SessionKey, *, spare: Session | None = None) -> None:
        """Drop the session kept under *key*, which was ended.

        Every connection attached to it is told, except those of *spare*, the
        session that asked: its connection ends with its command, after the
        reply.
        """
        session = self._sessions.pop(key, None)
        if self._users[key] == 0:
            self._locks.pop(key, None)  # guard drops it only while no session
        if session is not None and session is not spare:
            session.end_attachments()
        if key.role != CLI_ROLE:
            # A hook that never ran leaves status files; an ended session needs none.
            self._records.remove_status_files(key.session_id)
            self._records.remove(key)  # last: it logs a failure, never raises

    def snapshot(self) -> dict[SessionKey, Session]:
        """Return a copy of every session held, safe to iterate while awaiting."""
        return dict(self._sessions)

    @asynccontextmanager
    async def restoring(self, key: SessionKey) -> AsyncGenerator[bool]:
        """Hold *key* while a restart builds its session again.

        Yields ``False`` when the table already holds the key: a client came
        first, its session is newer than the kept record, and the restore leaves
        both alone.  Every hello and end for the key waits here until the restore
        of it is over, so none can be refused for want of a session the restore
        is about to bring back, and none is undone by it.
        """
        async with self.guard(key):
            yield key not in self._sessions

    @asynccontextmanager
    async def guard(self, key: SessionKey) -> AsyncGenerator[None]:
        """Serialize work on one session key, dropping its lock once it is idle."""
        self._users[key] += 1
        try:
            async with self._locks[key]:
                yield
        finally:
            self._users[key] -= 1
            if self._users[key] == 0:
                del self._users[key]
                if key not in self._sessions:
                    del self._locks[key]
