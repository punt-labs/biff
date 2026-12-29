"""Run one CLI command as a client of biffd."""

from __future__ import annotations

import asyncio
import json
import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, Self, cast, final

from biff.client.connection import DaemonClient
from biff.client.errors import DaemonError
from biff.client.host_link import HostLink
from biff.client.identity import ClientIdentity
from biff.client.plan_marker import PlanMarker
from biff.commands.cli_daemon_wire import WireResult
from biff.commands.session_selector_factory import SessionSelectorFactory
from biff.wire.run_dir import RunDir
from biff.wire.session_record import (
    CliSessionEndedError,
    CliSessionRecord,
    SessionOwner,
)
from biff.wire.unreadable_reply import UnreadableReplyError

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import JsonValue

    from biff.client.held_reply import HeldReply
    from biff.wire.command_result import CommandResult
    from biff.wire.session_select import SessionSelector

__all__ = ["Answer", "DaemonCommand", "Delivery", "ResultPrinter"]

_PENDING_TTY = "pending"
_NOT_NAMED = "biffd did not name this session; run: biff doctor"


class Delivery(Protocol):
    """A command's result and the means to show it; ``Answer`` is the real one."""

    @property
    def result(self) -> CommandResult:
        """What the command prints."""
        raise NotImplementedError

    async def deliver(self, show: Callable[[CommandResult], None]) -> None:
        """Show the result with *show*."""


@final
class ResultPrinter:
    """Prints a result as text or JSON, flushing so a closed pipe fails here."""

    __slots__ = ("_json", "_page", "_quiet")

    _json: bool
    _page: bool
    _quiet: bool

    def __new__(cls, *, json_output: bool, quiet: bool, page: bool = False) -> Self:
        """Print JSON when *json_output*, nothing but errors when *quiet*."""
        self = super().__new__(cls)
        self._json = json_output
        self._page = page
        self._quiet = quiet
        return self

    @staticmethod
    def _mail_page(result: CommandResult) -> str:
        payload = result.json_data
        fields = cast("dict[str, object]", payload) if isinstance(payload, dict) else {}
        page = {"text": result.text, "more": fields.get("more", 0)}
        return json.dumps(page, ensure_ascii=False)

    @staticmethod
    def _json_result(result: CommandResult) -> str:
        data = result.json_data if result.json_data is not None else result.text
        if isinstance(data, dict) and "joined" in data:
            data = {
                **cast("dict[str, object]", data),
                "text": result.text,
                "error": result.error,
            }
        return json.dumps(data, indent=2, default=str)

    def __call__(self, result: CommandResult) -> None:
        """Print *result* and flush stdout."""
        if self._page and not result.error:
            sys.stdout.write(self._mail_page(result) + "\n")
        elif self._json:
            sys.stdout.write(self._json_result(result) + "\n")
        elif result.error:
            sys.stderr.write(result.text + "\n")
        elif not self._quiet:
            sys.stdout.write(result.text + "\n")
        sys.stdout.flush()


@final
class Answer:
    """A command's result, which biffd counts delivered only once it was shown.

    Mail a ``read`` carries stays unread until :meth:`delivered`, so a result
    that fails to print, or to parse, loses nothing.
    """

    __slots__ = ("_client", "_held", "_wire")

    _client: DaemonClient
    _held: HeldReply
    _wire: WireResult

    def __new__(cls, wire: WireResult, held: HeldReply, client: DaemonClient) -> Self:
        """Hold *wire*, whose confirmation *held* still owes, on *client*."""
        self = super().__new__(cls)
        self._wire = wire
        self._held = held
        self._client = client
        return self

    @property
    def data(self) -> JsonValue:
        """The command's JSON payload."""
        return self._wire.data

    @property
    def result(self) -> CommandResult:
        """What the command prints."""
        return self._wire.command_result()

    async def deliver(self, show: Callable[[CommandResult], None]) -> None:
        """Show the result with *show*, then confirm it; confirm nothing if it fails."""
        try:
            show(self.result)
        except BaseException:
            await self.abandon()
            raise
        try:
            await self._held.confirm()
        finally:
            await self._client.close()

    async def abandon(self) -> None:
        """Close without confirming: whatever the reply carried stays undone."""
        await self._client.close()


@final
class DaemonCommand:
    """One invocation of the ``biff`` command: pick its session, ask biffd, print.

    The invocation attaches to a stored CLI session (an explicit name, the
    repo's pointed session, else a new one) and asks the daemon to run the
    command as that session.  The daemon owns the relay connection; this
    process holds none, and starts the daemon first when it is down.
    """

    FAILURES = (ValueError, OSError, TimeoutError, DaemonError)
    """What a command fails with: a bad session, an absent or refusing biffd, or a
    plan-gate marker that cannot be written."""

    @staticmethod
    def refused(failure: Exception) -> bool:
        """Distinguish a rejected request from a lost connection or session."""
        if isinstance(failure, DaemonError):
            return failure.rejected_request
        return isinstance(failure, ValueError) and not isinstance(
            failure, CliSessionEndedError
        )

    @staticmethod
    def words_of(failure: Exception) -> str:
        """Say why a command failed, in words a log may carry."""
        return DaemonError.loggable(failure)

    __slots__ = (
        "_bootstrapped",
        "_cwd",
        "_nudge",
        "_ref",
        "_run_dir",
        "_selector",
        "_session_id",
    )

    _cwd: str
    _nudge: Callable[[], int]
    _ref: str | None
    _run_dir: RunDir
    _selector: SessionSelector
    _session_id: str
    _bootstrapped: bool

    def __new__(
        cls,
        *,
        user_override: str | None,
        session_ref: str | None,
        run_dir: RunDir,
        nudge: Callable[[], int],
        repo: Path | None = None,
    ) -> Self:
        """Resolve who this invocation is; *nudge* returns the port biffd answers on.

        It runs in *repo* when given, else in the current directory.
        """
        self = super().__new__(cls)
        self._selector = SessionSelectorFactory.cli_selector(user_override, repo)
        self._ref = session_ref
        self._cwd = str((repo or Path.cwd()).absolute())
        self._run_dir = run_dir
        self._nudge = nudge
        self._session_id = ""
        self._bootstrapped = False
        return self

    @classmethod
    def for_this_process(
        cls,
        user_override: str | None,
        session_ref: str | None,
        repo: Path | None = None,
    ) -> Self:
        """Return the invocation at the default run directory; biffd starts if down."""
        run_dir = RunDir.default()

        def start_biffd() -> int:
            return HostLink().nudge(run_dir).ensure_running()

        return cls(
            user_override=user_override,
            session_ref=session_ref,
            run_dir=run_dir,
            nudge=start_biffd,
            repo=repo,
        )

    async def call(self, method: str, **params: JsonValue) -> Answer:
        """Run *method* in biffd as this invocation's session.

        Raises:
            ValueError: A named session cannot be used.
            ConnectionError: biffd is absent, cannot start, or sent an unreadable reply.
            DaemonError: biffd refused the request.
        """
        passive = method in ("who", "status") and params.get("passive") is True
        client, _ = await self.open(hold_talk=method == "talk_read", passive=passive)
        return await self._answer(client, method, params)

    async def plan(self, message: str) -> Answer:
        """Set the plan, then sync the plan-gate marker in this process.

        The marker is keyed on the harness session, which biffd does not have.
        When the marker cannot be written the plan is already published; the
        error says the edit gate will deny until it can be.
        """
        answer = await self.call("plan", message=message)
        try:
            if not answer.result.error:
                session = PlanMarker.declared_session() or self._session_id
                PlanMarker.sync(message, session)
        except BaseException:
            await answer.abandon()
            raise
        return answer

    async def tty(self, name: str) -> Answer:
        """Name the session; keep the stored record in step or undo the rename."""
        client, record = await self.open()
        answer = await self._answer(client, "tty", {"name": name})
        try:
            data = answer.data
            if not answer.result.error and isinstance(data, dict):
                await self._rename_or_undo(client, record, str(data["tty"]))
        except BaseException:
            await answer.abandon()
            raise
        return answer

    async def allocate(self, key: str) -> Answer:
        """Require a registered agent and keep the caller's default unchanged."""
        if self._selector.kind != "agent":
            msg = f"{self._selector.user} is not a registered agent in this checkout"
            raise ValueError(msg)
        if not key:
            msg = "missing allocation key"
            raise ValueError(msg)
        return await self._verb("session_new", {"allocation": key})

    async def session_new(self, tty: str, *, make_default: bool = True) -> Answer:
        """Create a session and optionally select it as the repository default."""
        run = self._pointing if make_default else self._verb
        return await run("session_new", {"tty": tty} if tty else {})

    async def session_use(self, ref: str) -> Answer:
        """Have biffd name the session *ref*, then point this repository at it."""
        return await self._pointing("session_use", {"ref": ref})

    async def session_ls(self, *, include_ended: bool, here: bool = False) -> Answer:
        """List this host's sessions, optionally scoped to the current repository."""
        params: dict[str, JsonValue] = {"include_ended": include_ended}
        if here:
            params["here"] = True
        return await self._verb("session_ls", params)

    async def session_end(self, ref: str) -> Answer:
        """Have biffd end the session *ref*."""
        return await self._verb("session_end", {"ref": ref})

    async def _verb(self, method: str, params: dict[str, JsonValue]) -> Answer:
        """Run the session verb *method* as this repository's session.

        A session this call made only to run as (the repository had none) is
        ended and forgotten first: the verb then sees just the sessions the user made
        (`ls --all` included), and a name the user asks for is not already taken.
        """
        # A temporary caller is never a valid default, even during allocation.
        client, record = await self.open(select_new=False)
        try:
            if self._bootstrapped:
                ended = WireResult.parse(
                    await client.request("session_end", ref=record.session_id)
                )
                if ended.error:
                    raise ValueError(ended.text)
                async with self._selector.store.lifecycle(record.session_id):
                    self._selector.store.expire(record.session_id)
        except BaseException:
            await client.close()
            raise
        return await self._answer(client, method, params)

    async def _pointing(self, method: str, params: dict[str, JsonValue]) -> Answer:
        """Run the session verb *method*; point the repo at the session it names.

        The pointer is this repository's, so biffd does not hold it.
        """
        answer = await self._verb(method, params)
        try:
            data = answer.data
            if not answer.result.error and isinstance(data, dict):
                sel = self._selector
                sel.pointer.write(sel.repo_root, str(data["id"]))
        except BaseException:
            await answer.abandon()
            raise
        return answer

    async def _answer(
        self, client: DaemonClient, method: str, params: dict[str, JsonValue]
    ) -> Answer:
        """Ask *client*; close it unless the reply parses, so nothing is confirmed."""
        try:
            held = await client.request_held(method, **params)
            return Answer(WireResult.parse(held.result), held, client)
        except BaseException:
            await client.close()
            raise

    async def _rename_or_undo(
        self, client: DaemonClient, record: CliSessionRecord, claimed: str
    ) -> None:
        """Rename the stored record; if that fails, put the relay name back."""
        try:
            async with self._selector.store.lifecycle(record.session_id):
                self._selector.store.rename(record.session_id, claimed)
        except (OSError, ValueError):
            await client.request("tty", name=record.tty)
            raise

    async def open(
        self, *, select_new: bool = True, hold_talk: bool = False, passive: bool = False
    ) -> tuple[DaemonClient, CliSessionRecord]:
        """Start biffd if down, connect as this session, and store it if new."""
        record, is_stored = await self._attach()
        port = await asyncio.to_thread(self._nudge)
        client = await DaemonClient.connect(
            run_dir=self._run_dir,
            port=port,
            identity=ClientIdentity(
                client="cli",
                passive=True if passive else None,
                session_id=record.session_id,
                main_agent_id=record.session_id if hold_talk else "",
                cwd=self._cwd,
                user=record.user,
            ),
        )
        try:
            if not is_stored:
                record = await self._store_named(record, client)
                if select_new:
                    sel = self._selector
                    sel.pointer.write(sel.repo_root, record.session_id)
        except BaseException:
            await client.close()
            raise
        self._session_id = record.session_id
        self._bootstrapped = not is_stored
        return client, record

    async def _attach(self) -> tuple[CliSessionRecord, bool]:
        """Return the session to run as, and whether it is already stored.

        A new session is only drafted here: it is stored once biffd has named it,
        so a command that never reaches biffd leaves no record behind.
        """
        sel = self._selector
        if self._ref is not None:
            return await self._renewed(sel.explicit(self._ref)), True
        pointed = sel.pointed()
        if pointed is not None:
            try:
                return await self._renewed(pointed), True
            except (CliSessionEndedError, FileNotFoundError):
                pass  # ended or expired since the pointer was read: draft a new one
        draft = CliSessionRecord.new(
            tty=_PENDING_TTY,
            owner=SessionOwner(
                user=sel.user,
                repo=sel.repo,
                repo_root=str(sel.repo_root),
                hostname=sel.hostname,
            ),
            now=datetime.now(UTC),
        )
        return draft, False

    async def _renewed(self, record: CliSessionRecord) -> CliSessionRecord:
        store = self._selector.store
        async with store.lifecycle(record.session_id):
            return store.attach(record.session_id, now=datetime.now(UTC))

    async def _store_named(
        self, draft: CliSessionRecord, client: DaemonClient
    ) -> CliSessionRecord:
        """Store *draft* under the tty name biffd claimed for it."""
        status = WireResult.parse(await client.request("status"))
        data = status.data
        name = data.get("tty_name") if isinstance(data, dict) else None
        if status.error or not isinstance(name, str) or name in ("", _PENDING_TTY):
            raise UnreadableReplyError(_NOT_NAMED)
        record = replace(draft, tty=name)
        self._selector.store.create(record)
        return record
