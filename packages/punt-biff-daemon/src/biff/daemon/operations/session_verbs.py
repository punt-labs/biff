"""The ``session`` verbs: create, list, select and end named CLI sessions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from biff.daemon.operations.session_host import SessionHost
from biff.wire.command_result import CommandResult
from biff.wire.session_record import CliSessionEndedError, CliSessionRecord

type IdentityLookup = Callable[[str, Path], tuple[str, str, str]]


@dataclass(frozen=True, slots=True)
class SessionVerbs:
    """The four ``session`` verbs, run against one :class:`SessionHost`."""

    host: SessionHost
    lookup: IdentityLookup | None = None

    async def _allocate(self, key: str) -> CliSessionRecord:
        # A held session can predate registration or revocation. Look up its
        # bound user in its own checkout without mutating any other attachment.
        if self.lookup is None:
            msg = "cannot verify agent registration"
            raise ValueError(msg)
        config = self.host.config
        _, display, kind = await asyncio.to_thread(
            self.lookup, config.user, self.host.selector.repo_root
        )
        current = config.model_copy(update={"kind": kind, "display_name": display})
        return await replace(self.host, config=current).allocate(key)

    async def new(self, tty: str | None, *, allocation: str = "") -> CommandResult:
        """Create a session and reserve its name; the caller points the repo at it."""
        if allocation and tty is not None:
            msg = "an allocation requires an automatic terminal name"
            raise ValueError(msg)
        try:
            record = (
                await self._allocate(allocation)
                if allocation
                else await self.host.create(tty)
            )
        except CliSessionEndedError:
            return CommandResult(
                text="This allocation has ended. Use a fresh key for a new session.",
                json_data={"code": "allocation_ended"},
                error=True,
            )
        return CommandResult(text=record.tty, json_data=self._row(record))

    async def ls(self, *, include_ended: bool, here: bool = False) -> CommandResult:
        """List this user's sessions on this host; *include_ended* adds ended."""
        host = self.host
        rows = [
            self._row(r)
            for r in host.selector.store.list()
            if r.user == host.config.user
            and r.hostname == host.hostname
            and (not here or r.repo == host.selector.repo)
            and (include_ended or r.state != "ended")
        ]
        if not rows:
            return CommandResult(text="No sessions.", json_data=rows)
        header = (
            f"{'NAME':<12}{'USER':<12}{'REPO':<16}{'STATE':<9}{'LAST ATTACHED':<26}ID"
        )
        lines = [
            f"{r['name']:<12}{r['user']:<12}{r['repo']:<16}{r['state']:<9}"
            f"{r['last_attached']:<26}{r['id']}"
            for r in rows
        ]
        return CommandResult(text="\n".join([header, *lines]), json_data=rows)

    async def use(self, ref: str) -> CommandResult:
        """Name the session *ref* for the caller to point at; no state change."""
        record = self.host.selector.explicit(ref)
        return CommandResult(text=record.tty, json_data=self._row(record))

    async def end(self, ref: str) -> CommandResult:
        """End *ref*, draining its inbox into the owner's mailbox first."""
        sel = self.host.selector
        record = sel.lookup(ref)
        if record.state == "ended":
            raise record.ended_error()
        sel.require_repo(record)
        ended = await self.host.end(record)
        return CommandResult(text=f"ended {ended.tty}", json_data=self._row(ended))

    @staticmethod
    def _row(record: CliSessionRecord) -> dict[str, str]:
        return {
            "name": record.tty,
            "user": record.user,
            "repo": record.repo,
            "state": record.state,
            "last_attached": record.last_attached_at.isoformat(timespec="seconds"),
            "id": record.session_id,
        }
